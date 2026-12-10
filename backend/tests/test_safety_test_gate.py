"""GHE-08 AT50 (DEV-490): a release waits until its own build has passed every safety-critical
test, the tests named by verified hazard controls, as recorded from the build's test report."""
import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, transaction

from foundation.cell_context import tenant_transaction
from modules.readiness.models import SafetyTestRun
from modules.safety.models import Hazard, HazardControl
from tests.test_readiness import (  # noqa: F401 - fixtures and helpers
    dev_login,
    release,
    show,
    sign_g3,
    world,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

SAFE = "tests/test_hazards.py::test_retiring_needs_a_reason_and_is_final"
OTHER = "tests/test_incidents.py::test_an_ordinary_incident_closes_without_a_hand_off"
BLOCKER = "g3.safety_tests:missing"


def control(w, test_ref=SAFE):
    with tenant_transaction(w.ctx):
        hazard = Hazard.objects.order_by("ref_no").first()
        assert hazard is not None
        HazardControl.objects.create(
            hazard_ref=hazard.public_id, control_no=f"C-{HazardControl.objects.count() + 1:03d}",
            kind="preventive", description="A booking is checked against the patient first",
            implementation="backend/modules/scheduling/services.py", test_ref=test_ref,
            state="verified", proposed_by_ref="iyer", verified_by_ref="c1",
            verified_build="build-2026.11.1",
            cell_id=w.ctx.cell_id, tenant_id=w.ctx.tenant_id)


def case(ref, outcome="passed", params=""):
    module, name = ref.split("::")
    classname = module.removesuffix(".py").replace("/", ".")
    inner = {"passed": "", "failed": '<failure message="assert 1 == 2"/>',
             "skipped": '<skipped message="not here"/>'}[outcome]
    return f'<testcase classname="{classname}" name="{name}{params}" time="0.1">{inner}</testcase>'


def report(tmp_path, *cases):
    path = tmp_path / "report.xml"
    path.write_text('<?xml version="1.0"?><testsuites><testsuite name="pytest">'
                    + "".join(cases) + "</testsuite></testsuites>", encoding="utf-8")
    return path


def record(rel, path, build=None):
    out = io.StringIO()
    call_command("record_safety_tests", release=rel["release_ref"], build=build or rel["build"],
                 report=str(path), stdout=out)
    return out.getvalue()


def ready_release(w):
    rel = release(w)
    sign_g3(w, rel)
    return rel


def test_with_no_safety_test_named_there_is_nothing_to_run(world):  # noqa: F811
    rel = ready_release(world)
    now = show(world, rel)
    assert now["decision"] == "g3_ready" and BLOCKER not in now["blockers"]


def test_a_named_safety_test_holds_the_release_until_its_build_passes_it(world, tmp_path):  # noqa: F811
    control(world)
    rel = ready_release(world)
    now = show(world, rel)
    assert now["decision"] == "no_go" and BLOCKER in now["blockers"]
    row = next(q for q in now["requirements"] if q["requirement"] == "safety_tests")
    assert row["reference"] == "no test run recorded for build build-2026.11.1"
    out = record(rel, report(tmp_path, case(SAFE), case(OTHER, "failed")))
    assert "recorded: 1 safety tests of 2 in the report, 0 not passed" in out
    now = show(world, rel)
    assert now["decision"] == "g3_ready" and BLOCKER not in now["blockers"]


def test_one_failed_safety_test_fails_the_release(world, tmp_path):  # noqa: F811
    control(world)
    control(world, OTHER)
    rel = ready_release(world)
    out = record(rel, report(tmp_path, case(SAFE), case(OTHER, "failed")))
    assert f"NOT PASSED {OTHER}" in out
    now = show(world, rel)
    assert now["decision"] == "no_go" and BLOCKER in now["blockers"]
    row = next(q for q in now["requirements"] if q["requirement"] == "safety_tests")
    assert row["reference"] == "1 of 2 safety tests did not pass"
    record(rel, report(tmp_path, case(SAFE), case(OTHER)))           # fixed: a new run passes
    assert show(world, rel)["decision"] == "g3_ready"


@pytest.mark.parametrize("cases", [
    lambda: [case(SAFE, params="[a]"), case(SAFE, "failed", params="[b]")],   # one case fails
    lambda: [case(SAFE, "skipped")],                                           # skipped
    lambda: [case(OTHER)],                                                     # never ran
])
def test_a_failing_case_a_skip_or_a_test_that_never_ran_does_not_count(world, tmp_path, cases):  # noqa: F811
    control(world)
    rel = ready_release(world)
    record(rel, report(tmp_path, *cases()))
    assert BLOCKER in show(world, rel)["blockers"]


def test_a_report_for_another_build_or_a_bad_report_is_refused(world, tmp_path):  # noqa: F811
    control(world)
    rel = ready_release(world)
    with pytest.raises(CommandError, match="build"):
        record(rel, report(tmp_path, case(SAFE)), build="build-something-else")
    bad = tmp_path / "bad.xml"
    bad.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><testsuites/>',
                   encoding="utf-8")
    with pytest.raises(CommandError, match="report"):
        record(rel, bad)
    with pytest.raises(CommandError, match="no such report"):
        record(rel, tmp_path / "missing.xml")
    assert BLOCKER in show(world, rel)["blockers"]


def test_a_recorded_run_cannot_be_changed_or_removed(world, tmp_path):  # noqa: F811
    control(world)
    rel = ready_release(world)
    record(rel, report(tmp_path, case(SAFE)))
    with tenant_transaction(world.ctx):
        with pytest.raises(DatabaseError), transaction.atomic():
            SafetyTestRun.objects.all().update(results={})
        with pytest.raises(DatabaseError), transaction.atomic():
            SafetyTestRun.objects.all().delete()


def test_the_release_shows_one_safety_record_from_hazard_to_this_builds_result(world, tmp_path):  # noqa: F811
    """GHE-08 AT41 (DEV-494): hazard, control, test, the build it was verified on, and the result
    of that test in the run recorded for the release's own build, with the report's fingerprint."""
    import hashlib

    control(world)
    rel = ready_release(world)
    before = show(world, rel)["safety_record"]
    assert before["test_run"] is None and before["chain"][0]["result"] == "not_run"
    path = report(tmp_path, case(SAFE))
    record(rel, path)
    found = show(world, rel)["safety_record"]
    assert found["build"] == rel["build"] and found["tuple_digest"] == rel["tuple_digest"]
    assert found["test_run"]["report_digest"] == hashlib.sha256(path.read_bytes()).hexdigest()
    [link] = found["chain"]
    assert link["control"] == "C-001" and link["test_ref"] == SAFE
    assert link["verified_build"] == "build-2026.11.1" and link["result"] == "passed"
    assert link["hazard"] and link["hazard_status"] == "ACCEPTED"
