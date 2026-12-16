"""A release waits until its build has passed every safety-critical test (GHE-08 AT50, DEV-490).

AT50: "Go-live dossier fails when one safety-critical integration test fails." Each verified hazard
control names the automated test that proves it (DEV-382), and the dossier already required those
tests to exist. Now their RESULT counts:

* The deploy step records the test report (JUnit XML, as `pytest --junitxml` writes it) for the
  release and its build: `python manage.py record_safety_tests --release ... --build ... --report
  report.xml`. Only the safety-critical tests are kept, each passed, failed, skipped or not_run.
* System requirement `safety_tests` (G3) is "signed" only when the latest run recorded for the
  release's own build has every safety-critical test passed. A parametrized test passes only when
  all its cases pass. No run for this build, a failure, a skip or a test that did not run at all
  holds the release at "no go", naming how many.
* With no verified control (so no safety test named yet) there is nothing to run: it is signed.
  The hazard register requirement already holds a release back until hazards have controls.
"""
from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET  # noqa: S405 - our own CI's report, parsed without entities
from typing import Any

from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.api import AuditOutcome, record
from modules.safety import api as safety

from .models import Release, SafetyTestRun

SAFETY_TESTS = "safety_tests"
KIND = "safety"
PASSED, FAILED, SKIPPED, NOT_RUN = "passed", "failed", "skipped", "not_run"
_WORST = {PASSED: 0, SKIPPED: 1, FAILED: 2}
_PARAMS = re.compile(r"\[.*\]$")


def _ref(case: ET.Element) -> str | None:
    """`tests/test_x.py::test_y` from a JUnit test case (classname `tests.test_x`, name
    `test_y[case]`). None for anything that is not one of our tests."""
    module = case.get("classname", "")
    name = _PARAMS.sub("", case.get("name", ""))
    if not module.startswith("tests.test_") or not name.startswith("test_"):
        return None
    return f"{module.replace('.', '/')}.py::{name}"


def parse_report(data: bytes) -> dict[str, str]:
    """Every test in the report and its outcome; a parametrized test takes its worst case."""
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["report"])
    try:
        root = ET.fromstring(data)  # noqa: S314 - no DTD or entities (refused above)
    except ET.ParseError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["report"]) from None
    found: dict[str, str] = {}
    for case in root.iter("testcase"):
        ref = _ref(case)
        if ref is None:
            continue
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = FAILED
        elif case.find("skipped") is not None:
            outcome = SKIPPED
        else:
            outcome = PASSED
        if _WORST[outcome] >= _WORST.get(found.get(ref, PASSED), 0):
            found[ref] = outcome
    return found


def record_run(*, release_ref: str, build: str, report: bytes, actor_ref: str) -> dict[str, Any]:
    """Keep the safety-critical results of one test report for this release and build. Call with
    the platform tenant bound."""
    rel = Release.objects.filter(release_ref=release_ref).first()
    if rel is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if rel.build != build:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["build"])
    every = parse_report(report)
    needed = safety.verified_test_refs()
    results = {ref: every.get(ref, NOT_RUN) for ref in needed}
    run = SafetyTestRun.objects.create(
        release=rel, build=build, results=results, total_tests=len(every),
        report_digest=hashlib.sha256(report).hexdigest(), recorded_by_ref=actor_ref[:40], kind=KIND,
        cell_id=rel.cell_id, tenant_id=rel.tenant_id)
    bad = sorted(ref for ref, outcome in results.items() if outcome != PASSED)
    record(actor_ref=actor_ref, action="readiness.safety_tests_recorded", object_type="release",
           object_ref=rel.public_id,
           outcome=AuditOutcome.DENIED if bad else AuditOutcome.ALLOWED,
           details={"safety_tests": len(results), "not_passed": len(bad),
                    "total_tests": len(every)})
    return {"run": run.public_id, "safety_tests": len(results), "not_passed": bad,
            "total_tests": len(every)}


def latest_result(test_ref: str) -> str | None:
    """GHE-22 T-45 (DEV-656): this safety test's result in the latest test run recorded for any
    build, or None when no run has been recorded at all (a development or test system where the
    deploy step never runs). A run that did not include the test says "not_run". Call with the
    platform tenant bound."""
    run = SafetyTestRun.objects.filter(kind=KIND).order_by("-created_at").first()
    if run is None:
        return None
    return str(run.results.get(test_ref, NOT_RUN))


def state(rel: Release) -> dict[str, Any]:
    """The `safety_tests` system requirement for this release."""
    needed = safety.verified_test_refs()

    def row(ok: bool, why: str) -> dict[str, Any]:
        return {"gate": "G3", "requirement": SAFETY_TESTS, "status": "signed" if ok else "missing",
                "signer": "", "role": "", "reference": why, "expires_on": None, "note": ""}

    if not needed:
        return row(True, "no safety test named yet")
    run = (SafetyTestRun.objects.filter(release=rel, build=rel.build, kind=KIND)
           .order_by("-created_at").first())
    if run is None:
        return row(False, f"no test run recorded for build {rel.build}")
    bad = [ref for ref in needed if run.results.get(ref, NOT_RUN) != PASSED]
    if bad:
        return row(False, f"{len(bad)} of {len(needed)} safety tests did not pass")
    return row(True, f"{len(needed)} of {len(needed)} safety tests passed")


def safety_record(rel: Release) -> dict[str, Any]:
    """GHE-08 AT41 (DEV-494): the clinical safety record of one release, as one chain: the build
    and its fingerprint, the test run recorded for that build, and for every verified control its
    hazard, the residual risk, the test that proves it, the build it was verified on and the
    test's result in this build's run."""
    run = (SafetyTestRun.objects.filter(release=rel, build=rel.build, kind=KIND)
           .order_by("-created_at").first())
    results = run.results if run is not None else {}
    chain = []
    for hazard in safety.trace()["hazards"]:
        for c in hazard["controls"]:
            if c["state"] != "verified":
                continue
            chain.append({
                "hazard": hazard["ref_no"], "hazard_status": hazard["status"],
                "residual_risk": hazard["residual_risk"], "control": c["control_no"],
                "test_ref": c["test_ref"], "verified_build": c["verified_build"],
                "result": results.get(c["test_ref"], NOT_RUN) if run is not None else NOT_RUN,
            })
    return {
        "build": rel.build, "tuple_digest": rel.tuple_digest,
        "test_run": None if run is None else {
            "report_digest": run.report_digest, "recorded_at": run.created_at.isoformat(),
            "total_tests": run.total_tests},
        "chain": chain,
    }
