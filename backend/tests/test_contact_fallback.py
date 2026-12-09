"""GHE-16 TC39 (DEV-449): a patient with no working digital route, or who needs another way.

An important update (here a cancelled appointment) about such a patient puts "contact this patient
another way" on the clinic's work queue; recording what was done closes it.
"""
import json

import pytest

from foundation import dispatch
from foundation.cell_context import tenant_transaction
from foundation.errors import ZoikoError
from foundation.outbox import relay_once
from modules.comms import api as comms
from modules.evidence.models import AuditEvent
from modules.workflow import api as workflow
from tests.test_attention import booked
from tests.test_clinician import Practice
from tests.test_email_notices import give_email, switch

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.PATIENT_APP_URL = "http://patient.test"
    comms.register_subscribers()
    workflow.register_subscribers()


@pytest.fixture
def p():
    return Practice()


def deliver():
    for _ in range(5):
        relay_once(dispatch.dispatch)


def contact_items(p):
    r = p.get("staff/work", subject="ops")
    assert r.status_code == 200, r.content
    return [i for i in json.loads(r.content)["items"] if i["kind"] == "contact_patient"]


def cancelled(p):
    booking = booked(p, confirm=True)
    deliver()
    r = p.post(f"bookings/{booking}/cancel", subject="ops")
    assert r.status_code == 200, r.content
    deliver()
    return booking


def task(p, item):
    r = p.get(f"staff/contact-tasks/{item['subject']}", subject="ops")
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def test_a_patient_nothing_digital_reaches_is_put_on_the_queue_until_contacted(p):
    cancelled(p)
    (item,) = contact_items(p)
    got = task(p, item)
    assert got["task"]["reason"] == "no_channel"
    assert got["task"]["notice_kind"] == "booking_cancelled"
    assert got["task"]["person"] == p.person
    assert "reached" in got["outcomes"]

    r = p.post(f"staff/contact-tasks/{item['subject']}", {"outcome": "reached"}, subject="ops")
    assert r.status_code == 200, r.content
    assert json.loads(r.content)["task"]["status"] == "done"
    deliver()
    assert contact_items(p) == []
    assert AuditEvent.objects.filter(action="comms.contact_attempt").count() == 1

    again = p.post(f"staff/contact-tasks/{item['subject']}", {"outcome": "reached"}, subject="ops")
    assert again.status_code == 409


def test_a_reachable_patient_gets_no_follow_up_unless_they_asked_for_another_way(p):
    give_email(p)
    switch(p, True)
    cancelled(p)
    assert contact_items(p) == []

    r = p.post(f"people/{p.person}/contact-needs",
               {"preferred_way": "phone_call", "needs": ["large_print"], "note": "Mornings"})
    assert r.status_code == 200, r.content
    assert json.loads(r.content)["contact"]["preferred_way"] == "phone_call"
    cancelled(p)
    (item,) = contact_items(p)
    got = task(p, item)
    assert got["task"]["reason"] == "asked"
    assert got["task"]["needs"]["needs"] == ["large_print"]


def test_an_ordinary_update_opens_nothing(p):
    booked(p, confirm=True)
    deliver()
    assert contact_items(p) == []


def test_not_reached_needs_a_note_and_keeps_the_task_open(p):
    cancelled(p)
    (item,) = contact_items(p)
    url = f"staff/contact-tasks/{item['subject']}"
    assert p.post(url, {"outcome": "not_reached"}, subject="ops").status_code == 422
    r = p.post(url, {"outcome": "not_reached", "note": "No answer at 10am"}, subject="ops")
    assert r.status_code == 200, r.content
    assert json.loads(r.content)["task"]["status"] == "open"
    deliver()
    assert len(contact_items(p)) == 1
    assert p.post(url, {"outcome": "letter_sent"}, subject="ops").status_code == 200
    deliver()
    assert contact_items(p) == []


def test_contact_needs_are_checked_and_kept_to_those_allowed(p):
    url = f"people/{p.person}/contact-needs"
    got = json.loads(p.get(url).content)
    assert got["contact"]["preferred_way"] == "digital"
    assert "braille" in got["needs"]
    assert p.post(url, {"preferred_way": "pigeon", "needs": []}).status_code == 422
    assert p.post(url, {"preferred_way": "letter", "needs": ["telepathy"]}).status_code == 422

    _, other = p.patient("pat2")
    assert p.get(f"people/{other}/contact-needs").status_code == 403
    assert p.post(f"people/{other}/contact-needs",
                  {"preferred_way": "letter", "needs": []}).status_code == 403

    booked(p, confirm=True)  # the clinic may set it once the patient is theirs
    r = p.post(url, {"preferred_way": "carer", "needs": ["carer_contact", "easy_read"]},
               subject="ops")
    assert r.status_code == 200, r.content
    assert json.loads(r.content)["contact"]["needs"] == ["easy_read", "carer_contact"]
    assert AuditEvent.objects.filter(action="comms.contact_needs_set").count() == 1


def test_a_task_belongs_to_its_clinic_and_staff_only(p):
    cancelled(p)
    (item,) = contact_items(p)
    assert p.get(f"staff/contact-tasks/{item['subject']}").status_code == 403
    with tenant_transaction(p.clinic.ctx), pytest.raises(ZoikoError):
        comms.get_fallback(item["subject"], "org_someone_else")
