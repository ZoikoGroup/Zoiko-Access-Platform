"""AT54 (DEV-484): closing an incident that touched patient safety starts a post-market
follow-up. A safety officer records it by the due date; a late one holds releases back."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.readiness.services import _incident_state
from modules.trust import api as trust
from modules.trust.incidents import FOLLOW_UP_DAYS
from modules.trust.models import Incident
from tests.test_incidents import checked, handoff, incidents, made, post, resolve, today

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

NOTE = "Checked 30 days of bookings after the fix: no repeat, hazard H03 unchanged"


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def platform():
    from tests.test_platform import Platform
    world = Platform()
    world.staff("sam", "R11")
    world.staff("iyer", "R12")
    return world


def followup(world, incident, subject="iyer", note=NOTE):
    return post(world, f"platform/incidents/{incident}/followup", {"note": note}, subject)


def closed_safety_incident(world) -> str:
    ref = made(world, safety_impact=True)
    assert handoff(world, ref).status_code == 200
    assert checked(world, ref).status_code == 200      # a second person checks it (DEV-590)
    assert resolve(world, ref).status_code == 200
    return ref


def make_late(world, ref):
    with tenant_transaction(world.ctx):
        Incident.objects.filter(public_id=ref).update(followup_due_on=today() - dt.timedelta(1))


def test_closing_a_safety_incident_starts_a_follow_up_and_an_ordinary_one_does_not(platform):
    ref = closed_safety_incident(platform)
    plain = made(platform)
    assert resolve(platform, plain).status_code == 200
    rows = {r["id"]: r for r in incidents(platform)}
    due = today() + dt.timedelta(days=FOLLOW_UP_DAYS)
    assert rows[ref]["followup_due_on"] == due.isoformat()
    assert rows[ref]["followup_overdue"] is False and rows[ref]["followup_at"] is None
    assert rows[plain]["followup_due_on"] is None
    assert followup(platform, plain).status_code == 409                 # nothing is due


def test_a_safety_officer_records_it_once_and_it_is_audited(platform):
    ref = closed_safety_incident(platform)
    assert followup(platform, ref, subject="sam").status_code == 403    # support cannot
    assert followup(platform, ref, note="ok").status_code == 422        # says what was checked
    assert followup(platform, "no-such-incident").status_code == 404
    assert followup(platform, ref).status_code == 200
    assert followup(platform, ref).status_code == 409                   # only once
    [row] = incidents(platform)
    assert row["followup_note"] == NOTE and row["followup_by"] and row["followup_at"]
    with tenant_transaction(platform.ctx):
        assert "incident.followup" in set(AuditEvent.objects.values_list("action", flat=True))


def test_an_open_safety_incident_has_no_follow_up_yet(platform):
    ref = made(platform, safety_impact=True)
    assert followup(platform, ref).status_code == 409


def test_a_late_follow_up_holds_releases_back_until_it_is_recorded(platform):
    ref = closed_safety_incident(platform)
    with tenant_transaction(platform.ctx):
        assert _incident_state()["status"] == "signed"                  # due, not yet late
    make_late(platform, ref)
    assert json.loads(platform.client.get(
        "/api/v1/platform/incidents", **platform.header(platform.tenant_public_id, "sam")
    ).content)["incidents"][0]["followup_overdue"] is True
    with tenant_transaction(platform.ctx):
        assert trust.followup_summary() == {"waiting": 1, "overdue": 1}
        state = _incident_state()
        assert state["status"] == "missing"
        assert state["reference"] == "1 post-market follow-up(s) overdue"
    assert followup(platform, ref).status_code == 200                   # late, still accepted
    with tenant_transaction(platform.ctx):
        assert trust.followup_summary() == {"waiting": 0, "overdue": 0}
        assert _incident_state()["status"] == "signed"
