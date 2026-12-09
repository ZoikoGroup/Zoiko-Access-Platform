"""A customer or the cell stays on HOLD while obligations remain (GHE-15 A-10, D-10; DEV-465)."""
import json

import pytest
from django.core.management import CommandError, call_command

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.readiness import api as readiness
from modules.rights import api as rights
from tests.test_clinician import Practice
from tests.test_platform import API, Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def world():
    return Platform()


@pytest.fixture
def p():
    return Practice()


def _hold(p, reason="Litigation"):
    with tenant_transaction(p.clinic.ctx):
        rights.legal_holds.place(person_ref=p.person, organization_ref=p.clinic.org,
                                 reason=reason, by="test")
    return p.person


def test_a_customer_with_nothing_owed_is_clear(world, p):
    found = readiness.decommission.check(customer_ref=p.clinic.tenant_public_id)
    assert found["state"] == "clear" and found["customers"][0]["blockers"] == {}


def test_a_standing_legal_hold_holds_the_customer_and_the_cell(world, p):
    person = _hold(p)
    one = readiness.decommission.check(customer_ref=p.clinic.tenant_public_id)
    assert one["state"] == "hold" and one["customers"][0]["blockers"] == {"legal_holds": 1}
    cell = readiness.decommission.check()
    assert cell["state"] == "hold"
    with pytest.raises(CommandError):
        call_command("decommission_check")
    with tenant_transaction(p.clinic.ctx):
        rights.legal_holds.lift(person_ref=person, note="Case closed", by="test")
    assert readiness.decommission.check(customer_ref=p.clinic.tenant_public_id)["state"] == "clear"


def test_every_check_is_kept_as_evidence_with_counts_only(world, p):
    person = _hold(p, reason="Regulator request")
    readiness.decommission.check(customer_ref=p.clinic.tenant_public_id)
    with tenant_transaction(world.ctx):
        row = AuditEvent.objects.filter(action="readiness.decommission_checked").latest("id")
    assert row.outcome == "denied" and row.details["legal_holds"] == 1
    assert person not in json.dumps(row.details) and "Regulator" not in json.dumps(row.details)


def test_zoiko_staff_can_ask_and_a_customer_cannot(world, p):
    world.staff("sam", "R11")
    r = world.client.get(API + f"platform/decommission-check?customer={p.clinic.tenant_public_id}",
                         **world.header(world.tenant_public_id, "sam"))
    assert r.status_code == 200, r.content
    assert json.loads(r.content)["state"] == "clear"
    assert p.get("platform/decommission-check", subject="ops").status_code == 403
