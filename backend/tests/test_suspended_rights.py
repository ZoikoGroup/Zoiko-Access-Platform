# ruff: noqa: F811  (pytest fixtures imported from another test file are named as arguments)
"""GHE-04 AT-30 (DEV-657): offboarding keeps the patients' data rights. While a customer is
suspended its patients may still sign in, but only to see, make and withdraw their data requests;
everything else waits for reinstatement. Its staff, and every other kind of login, stay out."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.trust import api as trust
from modules.trust.models import Status, Tenant
from tests.test_rights import dev_login, file, filed, mine, p  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def suspend(p, status=Status.SUSPENDED):
    Tenant.objects.filter(public_id=p.clinic.tenant_public_id).update(status=status)


def test_a_patient_of_a_suspended_clinic_can_still_make_and_see_a_data_request(p):
    suspend(p)
    me = p.get("me", subject="pat")
    assert me.status_code == 200 and json.loads(me.content)["limited"] is True
    made = filed(p)
    assert [r["id"] for r in mine(p)] == [made["id"]]
    r = p.post(f"rights/{made['id']}/withdraw", {"note": "Sorted it out another way"},
               subject="pat")
    assert r.status_code == 200, r.content


@pytest.mark.parametrize("path", ["bookings", "messages/threads", "my/emergency", "my/prescriptions"])
def test_everything_else_waits_for_reinstatement(p, path):
    suspend(p)
    r = p.get(path, subject="pat")
    assert r.status_code == 403
    assert json.loads(r.content)["fields"] == ["customer_suspended"]


def test_the_clinics_staff_stay_locked_out(p):
    suspend(p)
    for who in ("ops", "boss", "doc"):
        assert p.get("me", subject=who).status_code == 401
        assert p.get("staff/rights", subject=who).status_code == 401


def test_an_ended_customer_lets_nobody_in_and_reinstating_lifts_the_limit(p):
    suspend(p, Status.ENDED)
    assert p.get("me", subject="pat").status_code == 401
    suspend(p, Status.ACTIVE)
    me = json.loads(p.get("me", subject="pat").content)
    assert me["limited"] is False
    assert p.get("bookings", subject="pat").status_code == 200


def test_the_clinic_sees_the_request_when_it_is_reinstated(p):
    suspend(p)
    made = filed(p)
    suspend(p, Status.ACTIVE)
    staff = json.loads(p.get("staff/rights", subject="boss").content)["requests"]
    assert [r["id"] for r in staff] == [made["id"]]
    with tenant_transaction(p.clinic.ctx):
        assert trust.organization_names()
