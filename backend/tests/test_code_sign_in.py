"""Signing in with a one-time code, without the clinic's name or a password (DEV-896)."""
import datetime as dt
import json
import re
from typing import Any

import pytest
from django.test import Client

from foundation.cell_context import tenant_transaction
from foundation.models import QueuedEmail, QueuedText
from foundation.timeutil import utc_now
from modules.comms import phone as comms_phone
from modules.comms.models import EmailPreference
from modules.evidence.models import AuditEvent
from modules.trust import api as trust
from modules.trust.models import AuthToken, Credential, TokenPurpose
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
PASSWORD = "Correct-Horse-9"
API = "/api/v1/"


@pytest.fixture(autouse=True)
def real_login_only(settings):
    settings.DEBUG = False
    settings.DEV_AUTH_STUB = False


class Clinic(World):
    def account(self, login: str, *, email: str = "", verified: bool = True,
                kind=trust.ActorType.PATIENT, role: str = "R01", phone: str = "") -> str:
        with tenant_transaction(self.ctx):
            actor = trust.register_actor(actor_type=kind, issuer="local", subject=login)
            trust.assign_role(actor_public_id=actor.public_id, organization_public_id=self.org,
                              role_code=role, by="system")
            trust.set_password(actor.public_id, login=login, password=PASSWORD, by="system",
                               email=email or None)
            if email and verified:
                Credential.objects.filter(actor__public_id=actor.public_id).update(
                    email_verified_at=utc_now())
            if phone:
                EmailPreference.objects.create(
                    actor_ref=actor.public_id, phone_digest=comms_phone._number_digest(phone),
                    phone_verified_at=utc_now())
        return actor.public_id


def post(path: str, **body: Any):
    return Client().post(f"{API}{path}", data=json.dumps(body), content_type="application/json")


def last_email_code() -> str:
    row = QueuedEmail.objects.filter(kind="sign_in_code").order_by("-created_at").first()
    assert row is not None
    found = re.search(r"\b(\d{6})\b", row.body)
    assert found is not None
    return found.group(1)


def last_text_code() -> str:
    row = QueuedText.objects.filter(kind="sign_in_code").order_by("-created_at").first()
    assert row is not None
    found = re.search(r"\b(\d{6})\b", row.body)
    assert found is not None
    return found.group(1)


@pytest.fixture
def clinic():
    return Clinic()


# ------------------------------------------------------------------ the happy path
def test_a_patient_signs_in_with_only_their_email_and_the_code(clinic):
    actor = clinic.account("asha@example.org", email="asha@example.org")
    asked = post("auth/code", contact="  Asha@Example.org ")
    assert asked.status_code == 202 and asked.json() == {"sent": True}
    assert asked["Cache-Control"] == "no-store"
    done = post("auth/code/verify", contact="asha@example.org", code=last_email_code())
    assert done.status_code == 200, done.content
    body = done.json()
    assert body["actor"]["id"] == actor and body["token"] and body["home"]
    assert body["tenant"]["name"] == clinic.tenant_name          # found without being typed
    who = Client().get(f"{API}me", HTTP_AUTHORIZATION=f"Bearer {body['token']}")
    assert who.status_code == 200


def test_a_patient_signs_in_with_a_phone_number_they_proved(clinic):
    actor = clinic.account("ravi@example.org", phone="+447700900123")
    assert post("auth/code", contact="+44 7700 900123").status_code == 202
    text = QueuedText.objects.get(kind="sign_in_code")
    assert text.template == "code" and text.to_number == "+447700900123"
    done = post("auth/code/verify", contact="0044 7700 900123", code=last_text_code())
    assert done.status_code == 200 and done.json()["actor"]["id"] == actor


# ------------------------------------------------------------------ nothing is given away
@pytest.mark.parametrize("contact", ["nobody@example.org", "+447700900999"])
def test_an_unknown_address_or_number_gets_the_same_answer_and_nothing_is_sent(clinic, contact):
    asked = post("auth/code", contact=contact)
    assert asked.status_code == 202 and asked.json() == {"sent": True}
    assert not QueuedEmail.objects.filter(kind="sign_in_code").exists()
    assert not QueuedText.objects.filter(kind="sign_in_code").exists()


def test_no_code_to_an_unverified_email_or_an_unproved_number(clinic):
    clinic.account("new@example.org", email="new@example.org", verified=False)
    with tenant_transaction(clinic.ctx):     # the clinic typed a number in, never proved
        actor = trust.register_actor(actor_type=trust.ActorType.PATIENT, issuer="local",
                                     subject="typed")
        EmailPreference.objects.create(actor_ref=actor.public_id,
                                       phone_digest=comms_phone._number_digest("+447700900555"))
    post("auth/code", contact="new@example.org")
    post("auth/code", contact="+447700900555")
    assert not QueuedEmail.objects.filter(kind="sign_in_code").exists()
    assert not QueuedText.objects.filter(kind="sign_in_code").exists()


def test_staff_and_doctors_cannot_sign_in_with_a_code(clinic):
    clinic.account("desk@example.org", email="desk@example.org",
                   kind=trust.ActorType.FACILITY_USER, role="R04")
    clinic.account("dr@example.org", email="dr@example.org",
                   kind=trust.ActorType.CLINICIAN, role="R03")
    post("auth/code", contact="desk@example.org")
    post("auth/code", contact="dr@example.org")
    assert not QueuedEmail.objects.filter(kind="sign_in_code").exists()


@pytest.mark.parametrize("contact", ["", "asha", "07700 900123", "+12", "a@b", 42])
def test_a_contact_must_be_an_email_or_an_international_number(clinic, contact):
    assert post("auth/code", contact=contact).status_code == 422


# ------------------------------------------------------------------ guessing is limited
def test_a_wrong_code_is_refused_and_five_wrong_codes_end_it(clinic):
    clinic.account("asha@example.org", email="asha@example.org")
    post("auth/code", contact="asha@example.org")
    right = last_email_code()
    wrong = f"{(int(right) + 1) % 1_000_000:06d}"
    for _ in range(5):
        assert post("auth/code/verify", contact="asha@example.org", code=wrong).status_code == 401
    # Used up: even the right one no longer works.
    assert post("auth/code/verify", contact="asha@example.org", code=right).status_code == 401
    assert AuditEvent.objects.filter(action="auth.code_wrong").count() == 5


def test_a_code_works_once_and_expires_and_a_new_code_ends_the_old(clinic, monkeypatch):
    clinic.account("asha@example.org", email="asha@example.org")
    post("auth/code", contact="asha@example.org")
    first = last_email_code()
    post("auth/code", contact="asha@example.org")
    second = last_email_code()
    if first != second:
        assert post("auth/code/verify", contact="asha@example.org", code=first).status_code == 401
    assert post("auth/code/verify", contact="asha@example.org", code=second).status_code == 200
    assert post("auth/code/verify", contact="asha@example.org", code=second).status_code == 401
    post("auth/code", contact="asha@example.org")
    late = last_email_code()
    with tenant_transaction(clinic.ctx):
        AuthToken.objects.filter(purpose=TokenPurpose.SIGN_IN_CODE, used_at__isnull=True).update(
            expires_at=utc_now() - dt.timedelta(seconds=1))
    assert post("auth/code/verify", contact="asha@example.org", code=late).status_code == 401


def test_at_most_three_codes_in_fifteen_minutes(clinic):
    clinic.account("asha@example.org", email="asha@example.org")
    for _ in range(5):
        assert post("auth/code", contact="asha@example.org").status_code == 202
    assert QueuedEmail.objects.filter(kind="sign_in_code").count() == 3


def test_only_a_fingerprint_of_the_code_is_kept(clinic):
    clinic.account("asha@example.org", email="asha@example.org")
    post("auth/code", contact="asha@example.org")
    code = last_email_code()
    with tenant_transaction(clinic.ctx):
        row = AuthToken.objects.get(purpose=TokenPurpose.SIGN_IN_CODE)
    assert code not in row.token_hash and len(row.token_hash) == 64


# ------------------------------------------------------------------ one contact, several accounts
def test_a_shared_phone_offers_its_accounts_only_after_the_right_code(clinic):
    mum = clinic.account("mum@example.org", phone="+447700900123")
    son = clinic.account("son@example.org", phone="+447700900123")
    post("auth/code", contact="+447700900123")
    assert QueuedText.objects.filter(kind="sign_in_code").count() == 1      # one text, not two
    done = post("auth/code/verify", contact="+447700900123", code=last_text_code())
    assert done.status_code == 200
    choices = done.json()["choose"]
    assert {c["login"] for c in choices} == {"m***@example.org", "s***@example.org"}
    assert all(c["clinic"] == clinic.tenant_name for c in choices)
    picked = next(c for c in choices if c["login"].startswith("s"))
    signed = post("auth/code/choose", ticket=picked["ticket"])
    assert signed.status_code == 200 and signed.json()["actor"]["id"] == son != mum


def test_the_same_email_at_two_clinics_is_found_at_both(clinic):
    other = Clinic()
    clinic.account("asha@example.org", email="asha@example.org")
    other.account("asha@example.org", email="asha@example.org")
    post("auth/code", contact="asha@example.org")
    done = post("auth/code/verify", contact="asha@example.org", code=last_email_code())
    assert {c["clinic"] for c in done.json()["choose"]} == {clinic.tenant_name, other.tenant_name}


@pytest.mark.parametrize("ticket", ["", "zc1.e30.bad", "zt1.a.b", None])
def test_a_forged_choice_is_refused(clinic, ticket):
    assert post("auth/code/choose", ticket=ticket).status_code == 401


# ------------------------------------------------------------------ the rest of sign-in still holds
def test_an_authenticator_app_is_still_asked_for_after_the_code(clinic):
    actor = clinic.account("asha@example.org", email="asha@example.org")
    with tenant_transaction(clinic.ctx):
        Credential.objects.filter(actor__public_id=actor).update(totp_enabled_at=utc_now())
    post("auth/code", contact="asha@example.org")
    done = post("auth/code/verify", contact="asha@example.org", code=last_email_code())
    assert done.status_code == 200
    assert done.json()["second_step"] is True and "token" not in done.json()


def test_each_step_is_audited_without_the_code(clinic):
    actor = clinic.account("asha@example.org", email="asha@example.org")
    post("auth/code", contact="asha@example.org")
    code = last_email_code()
    post("auth/code/verify", contact="asha@example.org", code=code)
    sent = AuditEvent.objects.get(action="auth.code_sent", object_ref=actor)
    login = AuditEvent.objects.filter(action="auth.login", object_ref=actor).latest("created_at")
    assert sent.reason_code == "email" and login.reason_code == "code"
    assert not AuditEvent.objects.filter(reason_code__contains=code).exists()
