"""GHE-08 AT38 (DEV-495): an incident of unknown severity stays open until a VERIFIED clinician
evaluates it, and when nobody does within the time limit every safety officer is told, once."""
import datetime as dt

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.trust import api as trust
from modules.trust.models import Qualification
from modules.trust.oncall import ASSESS_WITHIN, assessment_overdue
from tests.test_incidents import (  # noqa: F401 - fixtures and helpers
    dev_login,
    incidents,
    made,
    platform,
    post,
    resolve,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def assess(world, ref, subject="iyer", severity="sev2"):
    return post(world, f"platform/incidents/{ref}/assess",
                {"severity": severity, "note": "Looked at the logs: one clinic, no harm"}, subject)


def later(hours):
    return FixedClock(utc_now() + dt.timedelta(hours=hours))


def test_only_a_safety_officer_with_a_registration_in_force_evaluates_it(platform):  # noqa: F811
    officer = platform.staff("iyer", "R12")
    ref = made(platform, severity="unknown")
    with tenant_transaction(platform.ctx):
        Qualification.objects.filter(actor__public_id=officer).update(status="withdrawn")
    refused = assess(platform, ref)
    assert refused.status_code == 403 and "registration" in refused.json().get("fields", [])
    assert incidents(platform)[0]["severity"] == "unknown"
    assert resolve(platform, ref).status_code == 422             # still cannot be closed
    with tenant_transaction(platform.ctx):
        Qualification.objects.filter(actor__public_id=officer).update(status="verified")
    assert assess(platform, ref).status_code == 200


def test_nobody_evaluating_it_in_time_is_flagged_once_and_stays_open(platform):  # noqa: F811
    platform.staff("iyer", "R12")
    ref = made(platform, severity="unknown")
    hours = ASSESS_WITHIN.total_seconds() / 3600
    with tenant_transaction(platform.ctx):
        assert assessment_overdue(clock=later(hours - 1)) == 0          # still within the time
        assert assessment_overdue(clock=later(hours + 1)) == 1
        assert assessment_overdue(clock=later(hours + 2)) == 0          # once
        steps = [s["kind"] for s in trust.incident_timeline(ref)]
    assert "assess_overdue" in steps
    [row] = incidents(platform)
    assert row["assessment_overdue"] is True and row["status"] == "open"
    assert assess(platform, ref).status_code == 200                    # late, still evaluated
    assert incidents(platform)[0]["assessment_overdue"] is False


def test_an_incident_with_a_known_severity_is_never_flagged(platform):  # noqa: F811
    made(platform, severity="sev2")
    with tenant_transaction(platform.ctx):
        assert assessment_overdue(clock=later(48)) == 0
