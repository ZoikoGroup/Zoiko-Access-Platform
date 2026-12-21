"""Each journey's runs are kept, so its share of good runs over 30 days shows (GHE-20 E-04,
DEV-708)."""
import datetime as dt
import json

import pytest

from foundation import journeys
from foundation.models import JourneyRun
from foundation.timeutil import utc_now
from modules.readiness import synthetic
from tests import test_error_budget, test_synthetic_journey
from tests.test_error_budget import call
from tests.test_synthetic_journey import Fake

configured, world = test_synthetic_journey.configured, test_error_budget.world   # fixtures

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def test_a_good_run_without_a_login_measures_only_find_care():
    synthetic.check(Fake())
    assert journeys.summary() == {"find_care": {
        "runs": 1, "good": 1, "share": 1.0, "last_failed_step": "", "target": 0.99,
        "state": "not_enough_runs"}}


def test_a_good_run_with_a_login_measures_both(settings):
    settings.ZOIKO_SYNTHETIC_LOGIN = "synthetic@example.org"
    synthetic.check(Fake())
    got = journeys.summary()
    assert set(got) == {"find_care", "sign_in"} and got["sign_in"]["good"] == 1


def test_a_failed_step_fails_the_journeys_it_belongs_to(settings):
    settings.ZOIKO_SYNTHETIC_LOGIN = "synthetic@example.org"
    synthetic.check(Fake(me=("/api/v1/me", (500, None))))
    got = journeys.summary()
    assert got["find_care"]["good"] == 1
    assert (got["sign_in"]["good"], got["sign_in"]["last_failed_step"]) == (0, "me")


def test_a_journey_stopped_before_it_started_counts_as_failed(settings):
    settings.ZOIKO_SYNTHETIC_LOGIN = "synthetic@example.org"
    synthetic.check(Fake(clinics=("/api/v1/public/clinics", (502, None))))
    got = journeys.summary()
    assert got["find_care"]["last_failed_step"] == "clinics"
    assert (got["sign_in"]["good"], got["sign_in"]["last_failed_step"]) == (0, "clinics")


def test_the_share_covers_thirty_days_and_old_runs_are_forgotten():
    now = utc_now()
    for days, ok in ((1, True), (2, True), (3, False), (40, False)):
        JourneyRun.objects.create(ran_at=now - dt.timedelta(days=days), journey="find_care",
                                  ok=ok, failed_step="" if ok else "clinics")
    got = journeys.summary()["find_care"]
    assert (got["runs"], got["good"], got["share"], got["last_failed_step"]) == (
        3, 2, 0.6667, "clinics")
    assert journeys.forget_old() == 1
    assert JourneyRun.objects.count() == 3


@pytest.fixture
def signed_in(settings):
    settings.DEBUG = settings.DEV_AUTH_STUB = True


@pytest.mark.usefixtures("signed_in")
def test_the_platform_error_budget_shows_the_journeys(world):
    synthetic.check(Fake())
    data = json.loads(call(world, "GET", "platform/error-budget", who="sam").content)
    assert data["journeys"]["find_care"]["runs"] == 1


# ------------------------------------------------------------------ the 99% target (DEV-710)
def runs(good, bad, journey="find_care"):
    now = utc_now()
    JourneyRun.objects.bulk_create(
        [JourneyRun(ran_at=now - dt.timedelta(minutes=5 * i), journey=journey, ok=True)
         for i in range(good)]
        + [JourneyRun(ran_at=now - dt.timedelta(minutes=5 * (good + i)), journey=journey,
                      ok=False, failed_step="clinics") for i in range(bad)])


@pytest.mark.parametrize(("good", "bad", "state"), [
    (285, 2, "not_enough_runs"),            # under a day of runs: never below target
    (286, 2, "healthy"),                    # 99.3%
    (280, 8, "below_target"),               # 97.2%
])
def test_a_journey_is_judged_against_99_percent_over_enough_runs(good, bad, state):
    runs(good, bad)
    assert journeys.summary()["find_care"]["state"] == state
    assert journeys.below_target() == (["find_care"] if state == "below_target" else [])


@pytest.mark.usefixtures("signed_in")
def test_a_journey_below_target_holds_every_release_until_overridden(world):
    from tests.test_error_budget import blockers, override
    from tests.test_readiness import release
    rel = release(world)
    assert "g3.error_budget:missing" not in blockers(world, rel)
    runs(280, 8)
    assert "g3.error_budget:missing" in blockers(world, rel)
    assert override(world, rel).status_code == 200                  # the safety officer, as before
    assert "g3.error_budget:missing" not in blockers(world, rel)


def test_the_target_is_part_of_the_agreed_definition():
    from modules.readiness import sli_definition
    agreed = sli_definition.pinned()
    assert agreed["agreed_in"] == "DEV-710"
    assert agreed["definition"]["journey_target"] == 0.99
