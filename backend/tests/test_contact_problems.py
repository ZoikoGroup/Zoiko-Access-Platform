"""A confirmed phone or email that reaches the wrong person (GHE-16 TC15, TC46): the address stops
counting as confirmed, nothing still queued for it goes, nothing is resent, the report is kept for
good, and a wrong recipient opens a safety incident with no patient details."""
import json

import pytest
from django.db import DatabaseError

from foundation.cell_context import tenant_transaction
from foundation.models import QueuedEmail, QueuedText
from foundation.texts import queue_text
from modules.comms import api as comms
from modules.comms.models import ContactProblem
from modules.trust.models import Credential, Incident
from tests.test_clinician import Practice
from tests.test_email_notices import ADDRESS, confirmed_booking, give_email, switch
from tests.test_platform import Platform
from tests.test_texts import NUMBER, give_phone, texts, verify_phone

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.PATIENT_APP_URL = "http://patient.test"
    settings.TEXT_PROVIDER = ""
    comms.register_subscribers()


@pytest.fixture
def p():
    Platform()                     # Zoiko's own space, where incidents are logged
    return Practice()


def with_phone(p):
    give_email(p)
    give_phone(p, "+44 7700 900123")
    verify_phone(p)
    switch(p, True)
    assert texts(p, True).status_code == 200


def report(p, body, subject="ops"):
    return p.post(f"people/{p.person}/contact-problems", body, subject=subject)


def phone_verified(p):
    with tenant_transaction(p.clinic.ctx):
        return comms.phone_verified(p.patient_actor, NUMBER)


# ------------------------------------------------------------------ TC15: a recycled number
def test_a_recycled_number_is_withdrawn_and_what_was_waiting_is_never_sent(p):
    with_phone(p)
    with tenant_transaction(p.clinic.ctx):
        queue_text(kind="patient_update", to_number=NUMBER, template="update")
    r = report(p, {"channel": "phone", "kind": "recycled"})
    assert r.status_code == 201, r.content
    done = json.loads(r.content)["problem"]
    assert done["cancelled"] == 1 and done["incident"] == ""
    assert not phone_verified(p)
    (row,) = QueuedText.objects.all()
    assert row.state == "cancelled" and row.body == "" and NUMBER not in row.to_number
    confirmed_booking(p)                              # a new update: no automatic resend
    assert QueuedText.objects.count() == 1
    assert Incident.objects.count() == 0


def test_the_person_can_say_their_own_number_is_no_longer_theirs(p):
    with_phone(p)
    r = p.post("my/contact-problem", {"channel": "phone"}, subject="pat")
    assert r.status_code == 201, r.content
    assert json.loads(r.content)["problem"]["source"] == "self"
    assert not phone_verified(p)


def test_a_person_cannot_report_a_wrong_recipient_about_themselves(p):
    with_phone(p)
    r = p.post("my/contact-problem", {"channel": "phone", "kind": "wrong_recipient"},
               subject="pat")
    assert r.status_code == 201                       # the kind is fixed: "no longer mine"
    assert json.loads(r.content)["problem"]["kind"] == "recycled"


# ------------------------------------------------------------------ TC46: a wrong recipient
def test_a_wrong_recipient_withdraws_the_address_keeps_evidence_and_opens_an_incident(p):
    give_email(p)
    with tenant_transaction(p.clinic.ctx):
        QueuedEmail.objects.create(kind="notice", to_address=ADDRESS, subject="s", body="b")
    r = report(p, {"channel": "email", "kind": "wrong_recipient",
                   "note": "A neighbour phoned to say they got this email"})
    assert r.status_code == 201, r.content
    done = json.loads(r.content)["problem"]
    assert done["cancelled"] == 1 and done["incident"]
    with tenant_transaction(p.clinic.ctx):
        assert Credential.objects.get(actor__public_id=p.patient_actor).email_verified_at is None
    (mail,) = QueuedEmail.objects.all()
    assert mail.state == "cancelled" and mail.body == "" and ADDRESS not in mail.to_address
    incident = Incident.objects.get()
    assert incident.safety_impact and incident.severity == "unknown"
    assert "Asha" not in incident.details and ADDRESS not in incident.details
    row = ContactProblem.objects.get()
    assert row.destination_digest and ADDRESS not in row.destination_digest


def test_a_wrong_recipient_needs_a_note(p):
    give_email(p)
    r = report(p, {"channel": "email", "kind": "wrong_recipient"})
    assert r.status_code == 422
    assert Incident.objects.count() == 0


def test_the_report_is_kept_for_good(p):
    with_phone(p)
    assert report(p, {"channel": "phone", "kind": "recycled"}).status_code == 201
    with pytest.raises(DatabaseError):
        with tenant_transaction(p.clinic.ctx):
            ContactProblem.objects.all().delete()
    listed = json.loads(p.get(f"people/{p.person}/contact-problems", subject="ops").content)
    assert [x["kind"] for x in listed["problems"]] == ["recycled"]


# ------------------------------------------------------------------ refusals
@pytest.mark.parametrize("body", [
    {"channel": "fax", "kind": "recycled"},
    {"channel": "phone", "kind": "lost"},
    {"channel": "phone", "kind": "recycled", "note": "x" * 201},
])
def test_a_malformed_report_changes_nothing(p, body):
    with_phone(p)
    assert report(p, body).status_code == 422
    assert phone_verified(p) and ContactProblem.objects.count() == 0


def test_nothing_to_withdraw_is_refused(p):
    assert report(p, {"channel": "phone", "kind": "recycled"}).status_code == 409


def test_a_patient_cannot_report_for_someone_else(p):
    with_phone(p)
    assert report(p, {"channel": "phone", "kind": "recycled"}, subject="pat").status_code == 403
    assert phone_verified(p)
