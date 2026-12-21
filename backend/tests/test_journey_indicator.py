"""The whole-journey indicator and the accessibility input to the release gate (GHE-18 E-04, H-06;
DEV-686)."""
import datetime as dt
import pathlib
import re

import pytest

from foundation import error_budget
from foundation.models import JourneyRun
from foundation.timeutil import FixedClock, utc_now
from modules.readiness import synthetic

pytestmark = pytest.mark.django_db
REPO = pathlib.Path(__file__).resolve().parent.parent.parent
GOOD = {
    "/readyz": (200, {"status": "ready"}),
    "/api/v1/public/capabilities": (200, {"approved": [], "markets": []}),
    "/api/v1/public/clinics": (200, {"clinics": []}),
}


def runs(ok: int, failed: int, step: str = "sign_in", days_ago: int = 1):
    at = utc_now() - dt.timedelta(days=days_ago)
    JourneyRun.objects.bulk_create(
        [JourneyRun(at=at, ok=True) for _ in range(ok)]
        + [JourneyRun(at=at, ok=False, failed_step=step) for _ in range(failed)])


@pytest.fixture(autouse=True)
def configured(settings):
    settings.ZOIKO_SYNTHETIC_BASE_URL = "https://zoiko.example/"
    settings.ZOIKO_SYNTHETIC_LOGIN = ""
    synthetic.forget()
    yield
    synthetic.forget()


def test_every_run_of_the_pretend_user_is_counted_whether_it_passed_or_not():
    synthetic.check(lambda m, u, b, h: GOOD[u.removeprefix("https://zoiko.example")])
    broken = dict(GOOD, **{"/api/v1/public/clinics": (502, None)})
    synthetic.check(lambda m, u, b, h: broken[u.removeprefix("https://zoiko.example")])
    whole = JourneyRun.objects.filter(journey="")       # the whole walk (named rows: DEV-751)
    got = list(whole.order_by("id").values_list("ok", "failed_step"))
    assert got == [(True, ""), (False, "clinics")]
    assert JourneyRun.objects.exclude(journey="").filter(ok=False, failed_step="clinics").exists()


def test_with_too_few_runs_there_is_no_verdict():
    runs(ok=10, failed=5)
    assert error_budget.journey()["state"] == "not_enough_traffic"


def test_a_healthy_journey_and_one_that_has_used_up_its_budget():
    runs(ok=1000, failed=2)
    good = error_budget.journey()
    assert good["state"] == "healthy" and good["runs"] == 1002
    runs(ok=0, failed=12, step="readiness")
    bad = error_budget.journey()
    assert bad["state"] == "exhausted"
    assert bad["failed_by_step"] == {"sign_in": 2, "readiness": 12}
    assert bad["last_run"]["ok"] in (True, False)


def test_a_failing_journey_does_not_hold_a_release_by_itself():
    runs(ok=0, failed=200)
    summary = error_budget.summary()
    assert summary["journey"]["state"] == "exhausted"
    assert summary["exhausted"] is False and summary["alerts"] == []


def test_the_indicator_holds_no_response_person_or_address():
    runs(ok=0, failed=1, step="sign_in")
    assert {f.name for f in JourneyRun._meta.get_fields()} == {
        "id", "at", "journey", "ok", "failed_step"}


def test_old_runs_are_forgotten_after_35_days():
    runs(ok=3, failed=1, days_ago=40)
    runs(ok=1, failed=0, days_ago=1)
    assert error_budget.forget_old(FixedClock(utc_now())) >= 4
    assert JourneyRun.objects.count() == 1


def test_a_release_cannot_pass_its_gate_without_the_accessibility_scan_passing():
    ci = (REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    gate = re.search(r"^  release-gate:\s*\n(?:\s*#.*\n)*\s*needs: \[([^\]]*)\]", ci, re.M)
    assert gate, "the release gate must name the jobs it needs"
    assert "robots" in [n.strip() for n in gate.group(1).split(",")]
    robot = (REPO / "frontend/e2e/tests/10-accessibility.spec.ts").read_text(encoding="utf-8")
    assert '"wcag22aa"' in robot and '"serious"' in robot and '"critical"' in robot
    assert "npx playwright test" in ci               # the robots job runs every robot, 10 included
