"""One notice from a clinic to many patients, with one recipient who is not approved (GHE-16 TC16,
DEV-433): the unapproved one is held back with a reason, the rest still get it, and nothing reaches
anyone who should not have it."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.models import QueuedEmail
from foundation.timeutil import utc_now
from modules.comms.models import Notification
from modules.evidence.models import AuditEvent
from modules.trust import api as trust
from tests.test_clinician import Practice
from tests.test_email_notices import ADDRESS, give_email, switch

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.PATIENT_APP_URL = "http://patient.test"


@pytest.fixture
def p():
    practice = Practice()
    practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return practice


def at_clinic(p, subject):
    _, person = p.patient(subject)
    with tenant_transaction(p.clinic.ctx):
        trust.link_person_to_site(person, p.clinic.org, "booking")
    return person


def send(p, people, notice="clinic_closed", subject="boss", key=""):
    headers = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    return p.post("staff/clinic-notices", {"notice": notice, "people": people},
                  subject=subject, **headers)


def notices_for(p, person):
    with tenant_transaction(p.clinic.ctx):
        return list(Notification.objects.filter(person_ref=person, kind="clinic_notice"))


def test_one_unapproved_recipient_is_held_back_and_the_rest_still_get_it(p):
    first, second = at_clinic(p, "pa1"), at_clinic(p, "pa2")
    _, elsewhere = p.patient("pa3")                     # this customer's, but not this clinic's
    r = send(p, [first, elsewhere, second])
    assert r.status_code == 201, r.content
    answer = json.loads(r.content)
    assert answer["result"] == {"batch": answer["result"]["batch"], "notice": "clinic_closed",
                                "sent": 2, "withheld": 1}
    assert answer["withheld"] == [{"person": elsewhere, "reason": "not_this_clinic"}]
    assert len(notices_for(p, first)) == len(notices_for(p, second)) == 1
    assert notices_for(p, elsewhere) == []
    (n,) = notices_for(p, first)
    assert n.title == "Your clinic will be closed for a time"
    with tenant_transaction(p.clinic.ctx):
        held = AuditEvent.objects.get(action="comms.clinic_notice_withheld")
        assert held.object_ref == elsewhere and held.reason_code == "not_this_clinic"
        sent = AuditEvent.objects.get(action="comms.clinic_notice_sent")
        assert sent.reason_code == "clinic_closed"
        assert sent.details == {"sent": 2, "withheld": 1}


def test_another_customers_patient_is_never_found(p):
    mine = at_clinic(p, "pa1")
    other = Practice()                                  # row-level security keeps it out of reach
    answer = json.loads(send(p, [mine, other.person]).content)
    assert answer["withheld"] == [{"person": other.person, "reason": "not_found"}]
    with tenant_transaction(other.clinic.ctx):
        assert not Notification.objects.filter(person_ref=other.person).exists()


def test_a_patient_recorded_as_having_died_is_sent_nothing(p):
    alive, died = at_clinic(p, "pa1"), at_clinic(p, "pa2")
    r = p.post(f"people/{died}/death", {"died_on": "2026-11-01", "source": "death_certificate"},
               subject="boss")
    assert r.status_code == 201, r.content
    answer = json.loads(send(p, [alive, died]).content)
    assert answer["result"]["sent"] == 1
    assert answer["withheld"] == [{"person": died, "reason": "deceased"}]
    assert notices_for(p, died) == []


def test_each_patients_own_email_choice_applies(p):
    with tenant_transaction(p.clinic.ctx):
        trust.link_person_to_site(p.person, p.clinic.org, "booking")
    give_email(p)
    assert switch(p, True).status_code == 200
    assert send(p, [p.person], notice="contact_clinic").status_code == 201
    (mail,) = QueuedEmail.objects.filter(kind="patient_update")
    assert mail.to_address == ADDRESS and "posted a notice" in mail.body
    assert "get in touch" not in mail.body               # the email says only "look", never what


def test_the_same_request_twice_sends_nothing_twice(p):
    person = at_clinic(p, "pa1")
    assert send(p, [person], key="notice-batch-0001").status_code == 201
    again = send(p, [person], key="notice-batch-0001")
    assert again.status_code == 200
    assert json.loads(again.content)["result"]["sent"] == 1
    assert len(notices_for(p, person)) == 1


def test_repeats_in_one_list_count_once(p):
    person = at_clinic(p, "pa1")
    result = json.loads(send(p, [person, person]).content)["result"]
    assert result["sent"] == 1 and len(notices_for(p, person)) == 1


@pytest.mark.parametrize("body", [
    {"notice": "anything you like", "people": ["x"]},
    {"notice": "clinic_closed", "people": []},
    {"notice": "clinic_closed", "people": "everyone"},
    {"notice": "clinic_closed", "people": ["x" * 23]},
    {"notice": "clinic_closed", "people": ["has a space"]},
    {"notice": "clinic_closed", "people": ["p"] * 501},
])
def test_a_malformed_request_sends_nothing(p, body):
    at_clinic(p, "pa1")
    assert p.post("staff/clinic-notices", body, subject="boss").status_code == 422
    with tenant_transaction(p.clinic.ctx):
        assert not Notification.objects.filter(kind="clinic_notice").exists()


def test_only_the_clinic_administrator_may_send(p):
    person = at_clinic(p, "pa1")
    for who in ("ops", "doc", "pat"):
        assert send(p, [person], subject=who).status_code == 403
    assert notices_for(p, person) == []


def test_the_notices_on_offer_are_a_fixed_list(p):
    listed = json.loads(p.get("staff/clinic-notices", subject="boss").content)["notices"]
    assert {n["code"] for n in listed} == {"clinic_closed", "contact_clinic", "service_change",
                                            "clinic_news"}


# ------------------------------------------------------------------ TC24: a recall after sending
def emailed_batch(p):
    """One notice to the patient, who has a confirmed email and asked for emails."""
    with tenant_transaction(p.clinic.ctx):
        trust.link_person_to_site(p.person, p.clinic.org, "booking")
    give_email(p)
    assert switch(p, True).status_code == 200
    r = send(p, [p.person])
    assert r.status_code == 201, r.content
    return json.loads(r.content)["result"]["batch"]


def recall(p, batch, subject="boss"):
    return p.post(f"staff/clinic-notices/{batch}/recall", subject=subject)


def test_a_recall_before_the_email_left_stops_it_and_removes_the_notice(p):
    batch = emailed_batch(p)
    r = recall(p, batch)
    assert r.status_code == 200, r.content
    done = json.loads(r.content)["batch"]
    assert done["removed_in_app"] == 1 and done["stopped"] == 1 and done["already_out"] == 0
    assert notices_for(p, p.person) == []
    (mail,) = QueuedEmail.objects.filter(kind="patient_update")
    assert mail.state == "cancelled" and mail.body == "" and ADDRESS not in mail.to_address


def test_an_email_already_delivered_cannot_be_recalled_and_says_so(p):
    from foundation import mail as mailer

    batch = emailed_batch(p)
    assert mailer.send_due().sent == 1                    # it has left: out of our hands
    with tenant_transaction(p.clinic.ctx):
        Notification.objects.filter(batch_ref=batch).update(read_at=utc_now())
    done = json.loads(recall(p, batch).content)["batch"]
    assert done["already_out"] == 1 and done["stopped"] == 0      # told, not hidden
    assert done["removed_in_app"] == 1 and done["seen_before"] == 1
    assert QueuedEmail.objects.get(kind="patient_update").state == "sent"   # unchanged
    with tenant_transaction(p.clinic.ctx):
        event = AuditEvent.objects.get(action="comms.clinic_notice_recalled")
        assert event.details["already_out"] == 1


def test_a_recall_touches_nothing_outside_its_batch(p):
    batch = emailed_batch(p)
    with tenant_transaction(p.clinic.ctx):
        other = mailer_queue(ADDRESS)                     # an ordinary update, same address
    recall(p, batch)
    other.refresh_from_db()
    assert other.state == "queued"


def mailer_queue(address):
    from foundation.mail import queue_email

    return queue_email(kind="patient_update", to_address=address,
                       values={"headline": "An appointment was moved.", "app_url": "http://x"})


def test_a_batch_is_recalled_once(p):
    batch = emailed_batch(p)
    assert recall(p, batch).status_code == 200
    assert recall(p, batch).status_code == 409


def test_another_clinics_batch_or_an_unknown_one_is_not_found(p):
    batch = emailed_batch(p)
    other = Practice()
    other.login("boss", trust.ActorType.FACILITY_USER, "R13")
    assert recall(other, batch).status_code == 404
    assert recall(p, "no-such-batch").status_code == 404
    assert len(notices_for(p, p.person)) == 1


def test_only_the_administrator_may_recall(p):
    batch = emailed_batch(p)
    for who in ("ops", "doc", "pat"):
        assert recall(p, batch, subject=who).status_code == 403
    assert len(notices_for(p, p.person)) == 1


def test_the_clinic_sees_its_batches_and_what_each_recall_did(p):
    batch = emailed_batch(p)
    recall(p, batch)
    (row,) = json.loads(p.get("staff/clinic-notices", subject="boss").content)["batches"]
    assert row["id"] == batch and row["sent"] == 1 and row["recalled_at"]
    assert row["stopped"] == 1 and row["already_out"] == 0


# ------------------------------------------------------------------ TC51: marketing consent
def agree(p, yes, subject="pat"):
    return p.post("access/consent", {"purpose": "clinic_news", "grant": yes}, subject=subject)


def test_marketing_reaches_only_patients_who_said_yes(p):
    agreed, never = at_clinic(p, "pa1"), at_clinic(p, "pa2")
    assert agree(p, True, subject="pa1").status_code == 200
    answer = json.loads(send(p, [agreed, never], notice="clinic_news").content)
    assert answer["result"]["sent"] == 1
    assert answer["withheld"] == [{"person": never, "reason": "no_marketing_consent"}]
    assert notices_for(p, never) == []                   # off until the patient says yes


def test_withdrawing_stops_waiting_marketing_but_never_care_messages(p):
    with tenant_transaction(p.clinic.ctx):
        trust.link_person_to_site(p.person, p.clinic.org, "booking")
    give_email(p)
    assert switch(p, True).status_code == 200
    assert agree(p, True).status_code == 200
    assert send(p, [p.person], notice="clinic_news").status_code == 201
    assert send(p, [p.person], notice="clinic_closed").status_code == 201   # a care notice
    assert QueuedEmail.objects.filter(state="queued").count() == 2

    assert agree(p, False).status_code == 200
    states = sorted(QueuedEmail.objects.values_list("state", flat=True))
    assert states == ["cancelled", "queued"]             # marketing stopped, care still goes
    kinds = [n.title for n in notices_for(p, p.person)]
    assert kinds == ["Your clinic will be closed for a time"]
    with tenant_transaction(p.clinic.ctx):
        event = AuditEvent.objects.get(action="comms.marketing_stopped")
        assert event.details == {"stopped": 1, "removed_in_app": 1}
    answer = json.loads(send(p, [p.person], notice="clinic_news").content)
    assert answer["withheld"] == [{"person": p.person, "reason": "no_marketing_consent"}]


def test_marketing_already_sent_is_not_pretended_away(p):
    from foundation import mail as mailer

    with tenant_transaction(p.clinic.ctx):
        trust.link_person_to_site(p.person, p.clinic.org, "booking")
    give_email(p)
    switch(p, True)
    agree(p, True)
    send(p, [p.person], notice="clinic_news")
    assert mailer.send_due().sent == 1
    assert agree(p, False).status_code == 200
    assert QueuedEmail.objects.get().state == "sent"
