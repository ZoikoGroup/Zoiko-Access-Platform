"""GHE-08 AT21 (DEV-486): an escalation nobody could take raises one platform incident that
touches patient safety, with counts only."""
import datetime as dt

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import UTC, FixedClock
from modules.orchestration import api as orchestration
from modules.trust.models import Incident
from tests.test_orchestration import accepted, dev_login, escalations, p, post, tick  # noqa: F401
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
TITLE = orchestration.unresolved.INCIDENT_TITLE


@pytest.fixture
def platform():
    return Platform()


def later(minutes):
    return FixedClock(dt.datetime.now(UTC) + dt.timedelta(minutes=minutes))


def raised(platform):
    with tenant_transaction(platform.ctx):
        return list(Incident.objects.filter(title=TITLE).values(
            "status", "safety_impact", "details", "severity"))


def test_an_escalation_waiting_too_long_raises_one_safety_incident(platform, p):  # noqa: F811
    accepted(p, subject="subject-4242")
    tick(p, 120)                                       # the timer fires: an escalation opens
    assert orchestration.unresolved.check(clock=later(150)) == 0     # 30 minutes: not yet
    assert raised(platform) == []
    assert orchestration.unresolved.check(clock=later(200)) == 1     # over an hour, nobody taken
    [row] = raised(platform)
    assert row["status"] == "open" and row["safety_impact"] is True
    assert row["severity"] == "unknown"                # a safety officer assesses it
    assert "1 escalation(s) in 1 customer(s)" in row["details"]
    assert "subject-4242" not in row["details"] and p.clinic.org not in row["details"]
    orchestration.unresolved.check(clock=later(260))   # still waiting: no second incident
    assert len(raised(platform)) == 1


def test_an_escalation_someone_took_raises_nothing(platform, p):  # noqa: F811
    accepted(p)
    tick(p, 120)
    [esc] = escalations(p)
    assert post(p, f"staff/workflows/escalations/{esc['public_id']}/record",
                {"reached": True, "note": "Lead took ownership"}, "ops").status_code == 200
    assert orchestration.unresolved.check(clock=later(200)) == 0
    assert raised(platform) == []


def test_a_failed_try_keeps_it_waiting_and_it_still_raises(platform, p):  # noqa: F811
    accepted(p)
    tick(p, 120)
    [esc] = escalations(p)
    assert post(p, f"staff/workflows/escalations/{esc['public_id']}/record",
                {"reached": False, "note": "No answer from the lab"}, "ops").status_code == 200
    assert orchestration.unresolved.check(clock=later(200)) == 1
    assert len(raised(platform)) == 1
