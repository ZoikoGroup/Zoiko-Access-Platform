"""A suspended organization gives no care, and people keep their rights over their data
(GHE-04 AT-30; DEV-603): patients and the administrator may still sign in, for data requests
only."""
import json
from typing import Any

import pytest
from django.test import Client

from foundation.cell_context import tenant_transaction
from modules.trust import api as trust
from modules.trust.models import Actor, Credential, Tenant
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

PASSWORD = "Correct-Horse-9"


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def p():
    practice = Practice()
    practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    with tenant_transaction(practice.clinic.ctx):
        for subject in ("pat", "boss", "ops"):
            actor = Actor.objects.get(tenant_id=practice.clinic.ctx.tenant_id, subject=subject)
            trust.set_password(actor.public_id, login=subject, password=PASSWORD, by="system")
    return practice


def set_status(p, status):
    Tenant.objects.filter(id=p.clinic.ctx.tenant_id).update(status=status)


def sign_in(p, who, password=PASSWORD):
    return Client().post("/api/v1/auth/login", json.dumps(
        {"organization": p.clinic.tenant_name, "login": who, "password": password}),
        content_type="application/json")


def call(token, path, body=None):
    headers: dict[str, Any] = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
    if body is None:
        return Client().get(f"/api/v1/{path}", **headers)
    return Client().post(f"/api/v1/{path}", json.dumps(body), content_type="application/json",
                         **headers)


def token(p, who):
    r = sign_in(p, who)
    assert r.status_code == 200, r.content
    return r.json()["token"]


def refused(response):
    return response.status_code == 403 and "suspended" in json.dumps(response.json().get("fields"))


def test_a_patient_can_still_ask_about_their_data_and_download_it(p):
    set_status(p, trust.Status.SUSPENDED)
    mine = token(p, "pat")
    assert call(mine, "me").json()["suspended"] is True
    made = call(mine, "rights", {"type": "access", "note": "Please send my records"})
    assert made.status_code == 201, made.content
    assert [r["id"] for r in call(mine, "rights").json()["requests"]] == [
        made.json()["request"]["id"]]
    assert call(mine, "my/export").status_code == 200
    # no care: everything else is refused
    for path in ("bookings", "my/health", "notifications"):
        assert refused(call(mine, path)), path


def test_the_administrator_answers_requests_and_can_do_nothing_else(p):
    set_status(p, trust.Status.SUSPENDED)
    case = call(token(p, "pat"), "rights", {"type": "access"}).json()["request"]["id"]
    boss = token(p, "boss")
    assert [r["id"] for r in call(boss, "staff/rights").json()["requests"]] == [case]
    for step in ("start", "verify", "complete"):
        r = call(boss, f"staff/rights/{case}/{step}", {"note": "Sent by post"})
        assert r.status_code == 200, (step, r.content)
    assert refused(call(boss, "staff/dashboard"))
    assert refused(call(boss, "staff/patients"))


def test_other_staff_cannot_sign_in_and_the_attempt_locks_nothing(p):
    before = token(p, "ops")
    set_status(p, trust.Status.SUSPENDED)
    for _ in range(12):
        assert sign_in(p, "ops").status_code == 401
    assert call(before, "me").status_code == 401           # an open session stops too
    with tenant_transaction(p.clinic.ctx):
        cred = Credential.objects.get(tenant_id=p.clinic.ctx.tenant_id, login="ops")
        assert cred.failed_attempts == 0 and cred.locked_until is None
    set_status(p, trust.Status.ACTIVE)
    assert sign_in(p, "ops").status_code == 200


def test_an_open_patient_session_is_cut_down_and_comes_back_on_reinstatement(p):
    mine = token(p, "pat")
    assert call(mine, "bookings").status_code == 200
    set_status(p, trust.Status.SUSPENDED)
    assert refused(call(mine, "bookings"))
    assert sign_in(p, "pat", "not-the-password-1").status_code == 401
    set_status(p, trust.Status.ACTIVE)
    assert call(mine, "bookings").status_code == 200
    assert call(mine, "me").json()["suspended"] is False


def test_nobody_new_can_register_with_a_suspended_organization(p):
    set_status(p, trust.Status.SUSPENDED)
    r = Client().post("/api/v1/auth/register", json.dumps(
        {"organization": p.clinic.tenant_name, "login": "new@example.org", "password": PASSWORD}),
        content_type="application/json")
    assert r.status_code == 403
