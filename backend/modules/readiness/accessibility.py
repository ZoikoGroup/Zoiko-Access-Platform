"""A release waits until its build passed the accessibility robot (GHE-18 H-06, DEV-871).

H-06: "Monitoring dashboard inaccessible to keyboard-only operator -> WCAG 2.2 AA accessibility
test fails release." Browser robot 10 scans every page of every app against the WCAG 2.2 AA rules
(frontend/e2e/tests/10-accessibility.spec.ts) and fails on any serious or critical finding. In CI
the robots write a JUnit report (frontend/e2e/test-results/junit.xml).

* The deploy step records that report for the release and its build:
  `python manage.py record_accessibility --release ... --build ... --report junit.xml`. Only the
  robot's scans (tests named "accessibility: ...") are kept, each passed, failed or skipped.
* System requirement `accessibility` (G3) is "signed" only when the latest run recorded for the
  release's own build has at least one scan and every scan passed. No run, a failed or skipped
  scan, or a report with no scan at all holds the release at "no go".

An automated scan finds roughly a third of the problems; a person with a keyboard and a screen
reader still has to test. That is the G3 sign-off's job, not this check's.
"""
from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET  # noqa: S405 - our own CI's report, parsed without entities
from typing import Any

from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.api import AuditOutcome, record

from .models import Release, SafetyTestRun

ACCESSIBILITY = "accessibility"
KIND = "accessibility"
PREFIX = "accessibility:"
PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"
MAX_SCANS = 50
_WORST = {PASSED: 0, SKIPPED: 1, FAILED: 2}


def parse_report(data: bytes) -> dict[str, str]:
    """Every accessibility scan in a Playwright JUnit report and its outcome."""
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["report"])
    try:
        root = ET.fromstring(data)  # noqa: S314 - no DTD or entities (refused above)
    except ET.ParseError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["report"]) from None
    found: dict[str, str] = {}
    for case in root.iter("testcase"):
        name = (case.get("name") or "").strip()
        if not name.startswith(PREFIX) or len(found) >= MAX_SCANS:
            continue
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = FAILED
        elif case.find("skipped") is not None:
            outcome = SKIPPED
        else:
            outcome = PASSED
        key = name[:120]
        if _WORST[outcome] >= _WORST[found.get(key, PASSED)]:   # a repeated scan keeps its worst
            found[key] = outcome
    return found


def record_run(*, release_ref: str, build: str, report: bytes, actor_ref: str) -> dict[str, Any]:
    """Keep the accessibility scans of one robot report for this release and build. Call with
    the platform tenant bound."""
    rel = Release.objects.filter(release_ref=release_ref).first()
    if rel is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if rel.build != build:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["build"])
    results = parse_report(report)
    run = SafetyTestRun.objects.create(
        release=rel, build=build, results=results, total_tests=len(results), kind=KIND,
        report_digest=hashlib.sha256(report).hexdigest(), recorded_by_ref=actor_ref[:40],
        cell_id=rel.cell_id, tenant_id=rel.tenant_id)
    bad = sorted(name for name, outcome in results.items() if outcome != PASSED)
    record(actor_ref=actor_ref, action="readiness.accessibility_recorded", object_type="release",
           object_ref=rel.public_id,
           outcome=AuditOutcome.DENIED if bad or not results else AuditOutcome.ALLOWED,
           details={"scans": len(results), "not_passed": len(bad)})
    return {"run": run.public_id, "scans": len(results), "not_passed": bad}


def state(rel: Release) -> dict[str, Any]:
    """The `accessibility` system requirement for this release."""

    def row(ok: bool, why: str) -> dict[str, Any]:
        return {"gate": "G3", "requirement": ACCESSIBILITY, "status": "signed" if ok else "missing",
                "signer": "", "role": "", "reference": why, "expires_on": None, "note": ""}

    run = (SafetyTestRun.objects.filter(release=rel, build=rel.build, kind=KIND)
           .order_by("-created_at").first())
    if run is None:
        return row(False, f"no accessibility scan recorded for build {rel.build}")
    if not run.results:
        return row(False, "the recorded robot report has no accessibility scan in it")
    bad = [name for name, outcome in run.results.items() if outcome != PASSED]
    if bad:
        return row(False, f"{len(bad)} of {len(run.results)} accessibility scans did not pass")
    return row(True, f"{len(run.results)} of {len(run.results)} accessibility scans passed")
