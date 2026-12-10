"""GHE-08 AT39 (DEV-485): an incident is kept when the feature it is about is suspended, and a cell
cannot be decommissioned while an incident is still open or its post-market follow-up is owed."""
import json

import pytest
from django.db import DatabaseError, transaction

from foundation.cell_context import tenant_transaction
from modules.readiness import api as readiness
from modules.trust.models import Incident, IncidentEvent
from tests.test_connector_certification import partner, step, take_live, world  # noqa: F401
from tests.test_incident_followup import NOTE, closed_safety_incident, followup
from tests.test_incidents import incidents, made, resolve
from tests.test_platform import API

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def timeline(w, ref):
    r = w.client.get(API + f"platform/incidents/{ref}/timeline",
                     **w.header(w.tenant_public_id, "sam"))
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def test_an_incident_outlives_the_suspension_of_the_partner_it_is_about(world, partner):  # noqa: F811
    take_live(world)
    ref = made(world, title="Partner bookings failing", severity="sev2")
    with tenant_transaction(world.ctx):
        Incident.objects.filter(public_id=ref).update(partner_ref="acme-booking")
    before = next(r for r in incidents(world) if r["id"] == ref)
    steps_before = timeline(world, ref)
    assert step(world, "suspend", "noor", note="failed a security retest").status_code == 200
    after = next(r for r in incidents(world) if r["id"] == ref)
    assert after == before and timeline(world, ref) == steps_before
    assert resolve(world, ref).status_code == 200          # and it can still be worked and closed


def test_an_open_incident_holds_the_cell_decommission_until_it_is_closed(world):  # noqa: F811
    assert readiness.decommission.check()["state"] == "clear"
    ref = made(world)
    held = readiness.decommission.check()
    assert held["state"] == "hold" and held["incidents_open"] == 1
    assert resolve(world, ref).status_code == 200
    assert readiness.decommission.check()["state"] == "clear"
    assert any(r["id"] == ref for r in incidents(world))      # closed, still on the record


def test_a_follow_up_still_owed_holds_the_cell_decommission(world):  # noqa: F811
    ref = closed_safety_incident(world)
    held = readiness.decommission.check()
    assert held["state"] == "hold" and held["followups_waiting"] == 1
    assert held["incidents_open"] == 0
    assert followup(world, ref, note=NOTE).status_code == 200
    assert readiness.decommission.check()["state"] == "clear"


def test_the_database_refuses_to_delete_an_incident_or_its_history(world):  # noqa: F811
    ref = made(world)
    with tenant_transaction(world.ctx):
        with pytest.raises(DatabaseError), transaction.atomic():
            Incident.objects.filter(public_id=ref).delete()
        with pytest.raises(DatabaseError), transaction.atomic():
            IncidentEvent.objects.all().delete()
        assert Incident.objects.filter(public_id=ref).exists()
