"""DEV-451: the public website's "talk to us" form, Zoiko support's list of requests, and the
list of clinics where a patient may sign up themselves."""
import json

import pytest
from django.test import Client

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.inquiry.models import Inquiry
from modules.trust import api as trust
from tests.test_api import API
from tests.test_clinician import Practice
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

FORM = {"kind": "clinic", "name": "Asha Rao", "organization": "Riverside Clinic",
        "email": "Asha@Riverside.example", "phone": "+44 20 7946 0000", "city": "Leeds",
        "message": "We'd like a demo.", "consent": True}


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def zoiko():
    p = Platform()
    p.staff("sam", "R11")
    return p


def send(body):
    return Client().post(API + "public/inquiries", json.dumps(body),
                         content_type="application/json")


def listed(p, subject="sam", status=""):
    r = p.client.get(API + f"platform/inquiries{'?status=' + status if status else ''}",
                     **p.header(p.tenant_public_id, subject))
    return r


def test_a_request_is_stored_sealed_and_support_can_follow_it_up(zoiko):
    r = send(FORM)
    assert r.status_code == 201, r.content
    ref = r.json()["reference"]
    with tenant_transaction(zoiko.ctx):
        row = Inquiry.objects.get(public_id=ref)
        assert "Asha" not in row.name_enc and "riverside" not in row.email_enc
    (item,) = listed(zoiko).json()["items"]
    assert item["name"] == "Asha Rao" and item["email"] == "asha@riverside.example"
    assert item["status"] == "new" and item["organization"] == "Riverside Clinic"

    r = zoiko.client.post(API + f"platform/inquiries/{ref}/contacted",
                          json.dumps({"note": "Called, demo on Friday"}),
                          content_type="application/json",
                          **zoiko.header(zoiko.tenant_public_id, "sam"))
    assert r.status_code == 200, r.content
    assert r.json()["item"]["status"] == "contacted"
    assert listed(zoiko, status="new").json()["items"] == []
    assert AuditEvent.objects.filter(action="inquiry.received").count() == 1
    assert AuditEvent.objects.filter(action="inquiry.contacted").count() == 1


def test_bad_fields_are_named_and_consent_is_required(zoiko):
    r = send({**FORM, "email": "not-an-email", "consent": False, "kind": "spaceship"})
    assert r.status_code == 422
    assert set(r.json()["fields"]) >= {"email", "consent", "kind"}
    with tenant_transaction(zoiko.ctx):
        assert Inquiry.objects.count() == 0


def test_a_robot_or_a_repeat_stores_one_request_at_most(zoiko):
    trap = send({**FORM, "website": "http://spam.example"})
    assert trap.status_code == 201 and trap.json()["received"] is True
    first, again = send(FORM).json()["reference"], send(FORM).json()["reference"]
    assert first == again
    with tenant_transaction(zoiko.ctx):
        assert Inquiry.objects.count() == 1


def test_only_zoiko_support_reads_the_requests(zoiko):
    send(FORM)
    practice = Practice()
    assert practice.get("platform/inquiries", subject="ops").status_code == 403
    assert listed(zoiko).status_code == 200


def test_the_clinic_list_shows_only_clinics_that_let_patients_sign_up(zoiko):
    open_clinic, closed_clinic = Practice(), Practice()
    with tenant_transaction(open_clinic.clinic.ctx):
        trust.set_self_registration(True, by="system")
    names = [c["name"] for c in Client().get(API + "public/clinics").json()["clinics"]]
    open_name = next(t["name"] for t in trust.list_tenants()
                     if t["public_id"] == open_clinic.clinic.tenant_public_id)
    closed_name = next(t["name"] for t in trust.list_tenants()
                       if t["public_id"] == closed_clinic.clinic.tenant_public_id)
    assert open_name in names and closed_name not in names
