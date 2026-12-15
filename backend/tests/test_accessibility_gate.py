"""GHE-18 H-06 (DEV-626): a release waits until its own build passed the WCAG 2.2 AA accessibility
robot, as recorded from the robots' JUnit report."""
import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from foundation.cell_context import tenant_transaction
from modules.readiness.models import SafetyTestRun
from tests.test_readiness import (  # noqa: F401 - fixtures and helpers
    G3,
    attest,
    dev_login,
    release,
    show,
    world,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
BLOCKER = "g3.accessibility:missing"


def case(name, outcome="passed"):
    inner = {"passed": "", "failed": '<failure message="1 serious finding"/>',
             "skipped": "<skipped/>"}[outcome]
    return (f'<testcase name="{name}" classname="10-accessibility.spec.ts" time="2">'
            f"{inner}</testcase>")


def report(tmp_path, *cases):
    path = tmp_path / "junit.xml"
    path.write_text('<?xml version="1.0"?><testsuites><testsuite name="robots">'
                    + "".join(cases) + "</testsuite></testsuites>", encoding="utf-8")
    return path


def record(rel, path, build=None):
    out = io.StringIO()
    call_command("record_accessibility", release=rel["release_ref"],
                 build=build or rel["build"], report=str(path), stdout=out)
    return out.getvalue()


def signed_without_scan(w):
    rel = release(w)
    for n, requirement in enumerate(G3, start=1):
        assert attest(w, rel, requirement, f"s{n}").status_code == 200
    assert attest(w, rel, "cto_signoff", "cto").status_code == 200
    assert attest(w, rel, "clinical_lead_signoff", "lead").status_code == 200
    return rel


def requirement(now):
    return next(q for q in now["requirements"] if q["requirement"] == "accessibility")


def test_a_release_without_a_recorded_scan_is_held(world):  # noqa: F811
    rel = signed_without_scan(world)
    now = show(world, rel)
    assert now["decision"] == "no_go" and BLOCKER in now["blockers"]
    assert "no accessibility scan recorded" in requirement(now)["reference"]


def test_a_passing_scan_for_this_build_releases_it(world, tmp_path):  # noqa: F811
    rel = signed_without_scan(world)
    out = record(rel, report(tmp_path, case("accessibility: staff console"),
                             case("accessibility: patient app"),
                             case("bookings: a patient books")))           # not a scan: ignored
    assert "recorded: 2 accessibility scans, 0 not passed" in out
    now = show(world, rel)
    assert now["decision"] == "g3_ready" and BLOCKER not in now["blockers"]
    assert requirement(now)["reference"] == "2 of 2 accessibility scans passed"


@pytest.mark.parametrize("outcome", ["failed", "skipped"])
def test_one_failed_or_skipped_scan_holds_the_release(world, tmp_path, outcome):  # noqa: F811
    rel = signed_without_scan(world)
    out = record(rel, report(tmp_path, case("accessibility: staff console"),
                             case("accessibility: platform app", outcome)))
    assert "NOT PASSED accessibility: platform app" in out
    now = show(world, rel)
    assert now["decision"] == "no_go" and BLOCKER in now["blockers"]
    assert requirement(now)["reference"] == "1 of 2 accessibility scans did not pass"


def test_a_report_with_no_scan_in_it_holds_the_release(world, tmp_path):  # noqa: F811
    rel = signed_without_scan(world)
    record(rel, report(tmp_path, case("bookings: a patient books")))
    now = show(world, rel)
    assert BLOCKER in now["blockers"] and "no accessibility scan in it" in (
        requirement(now)["reference"])


def test_the_latest_run_counts_so_a_fix_releases_it(world, tmp_path):  # noqa: F811
    rel = signed_without_scan(world)
    record(rel, report(tmp_path, case("accessibility: staff console", "failed")))
    assert BLOCKER in show(world, rel)["blockers"]
    record(rel, report(tmp_path, case("accessibility: staff console")))
    assert show(world, rel)["decision"] == "g3_ready"


def test_a_report_for_another_build_is_refused(world, tmp_path):  # noqa: F811
    rel = signed_without_scan(world)
    with pytest.raises(CommandError, match="build"):
        record(rel, report(tmp_path, case("accessibility: staff console")), build="other-build")


def test_a_report_with_entities_is_refused(world, tmp_path):  # noqa: F811
    rel = signed_without_scan(world)
    path = tmp_path / "evil.xml"
    path.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e "x">]><testsuites/>')
    with pytest.raises(CommandError, match="report"):
        record(rel, path)


def test_safety_test_runs_and_scans_do_not_mix(world, tmp_path):  # noqa: F811
    rel = signed_without_scan(world)
    record(rel, report(tmp_path, case("accessibility: staff console")))
    with tenant_transaction(world.ctx):
        assert list(SafetyTestRun.objects.values_list("kind", flat=True)) == ["accessibility"]
    assert "g3.safety_tests:missing" not in show(world, rel)["blockers"]
