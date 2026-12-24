""""I'm running behind" (DEV-902): the doctor says they are about N minutes behind today; each of
their confirmed appointments still to see today shows it, and the patients are told. Times are
kept; nothing else changes."""

import datetime as dt
import json

import pytest

from foundation import dispatch, event_catalog
from foundation.cell_context import tenant_transaction
from foundation.models import QueuedEmail
from foundation.outbox import relay_once
from modules.comms import api as comms
from modules.comms.models import Notification
from modules.scheduling.models import Booking, BookingEvent, Slot
from tests.test_api import book
from tests.test_clinician import Practice
from tests.test_email_notices import give_email, switch

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.PATIENT_APP_URL = "http://patient.test"
    comms.register_subscribers()


@pytest.fixture
def p():
    practice = Practice()
    practice.add_times(practice.doc, count=3)
    return practice


@pytest.fixture
def approved(monkeypatch):
    """The patient-message event as it will be once the lead and safety officer approve it."""
    monkeypatch.setitem(event_catalog.EVENTS, "booking.delayed.v1", event_catalog._BOOKING)


def settle():
    for _ in range(4):
        relay_once(dispatch.dispatch)


def appointment(p, starts_in=dt.timedelta(minutes=5), confirm=True):
    """A booking with the doctor, moved to start `starts_in` from now."""
    slot = p.slot_of("doc")                      # the first time with the doctor still free
    booking = json.loads(book(p, slot, subject="pat").content)["booking"]["id"]
    if confirm:
        assert p.post(f"bookings/{booking}/confirm", subject="ops").status_code == 200
    start = dt.datetime.now(dt.timezone.utc).replace(microsecond=0) + starts_in
    with tenant_transaction(p.clinic.ctx):
        Slot.objects.filter(public_id=slot).update(
            starts_at=start, ends_at=start + dt.timedelta(minutes=30))
    return booking


def behind(p, minutes, subject="doc"):
    return p.post("clinician/running-behind", {"minutes": minutes}, subject=subject)


def seen_by(p, subject, booking):
    rows = json.loads(p.get("bookings", subject=subject).content)["bookings"]
    return {b["id"]: b for b in rows}[booking]


def delay_of(p, booking):
    with tenant_transaction(p.clinic.ctx):
        return Booking.objects.get(public_id=booking).clinic_delay_minutes


def notices(p):
    with tenant_transaction(p.clinic.ctx):
        return list(Notification.objects.filter(kind="booking_delayed").order_by("created_at"))


def test_the_doctor_says_they_are_behind_and_patient_and_desk_see_it(p):
    booking = appointment(p)
    r = behind(p, 20)
    assert r.status_code == 200, r.content
    assert json.loads(r.content) == {"minutes": 20, "changed": 1}
    for who in ("pat", "ops"):
        shown = seen_by(p, who, booking)["clinic_delay"]
        assert shown["minutes"] == 20 and shown["said_at"], who
    row = seen_by(p, "ops", booking)
    assert (row["status"], row["attendance"]) == ("confirmed", None)     # nothing else changes
    with tenant_transaction(p.clinic.ctx):
        last = BookingEvent.objects.filter(booking__public_id=booking).order_by("seq").last()
    assert last is not None
    assert (last.event_type, last.source) == ("clinic_delay", "clinic")


def test_the_patient_is_told_in_the_app_and_by_email_with_no_care_details(p, approved):
    give_email(p)
    assert switch(p, True).status_code == 200
    booking = appointment(p)
    settle()
    before = QueuedEmail.objects.filter(kind="appointment_update").count()
    assert behind(p, 30).status_code == 200
    settle()
    (notice,) = notices(p)
    assert notice.booking_ref == booking and notice.title == "Your doctor is running late"
    assert "about 30 minutes behind" in notice.body and "Your time is kept" in notice.body
    mails = list(QueuedEmail.objects.filter(kind="appointment_update").order_by("created_at"))
    assert len(mails) == before + 1
    mail = mails[-1]
    assert "There is an update about an appointment today." in mail.body
    assert "http://patient.test/a/" in mail.body
    for secret in ("minutes", "General check-up", p.person):
        assert secret not in mail.body, secret


def test_patients_are_told_only_when_the_delay_grows(p, approved):
    appointment(p)
    assert behind(p, 20).status_code == 200
    assert behind(p, 20).status_code == 200                  # the same again: nothing
    assert json.loads(behind(p, 20).content)["changed"] == 0
    assert behind(p, 10).status_code == 200                  # catching up: shown, not sent
    settle()
    assert len(notices(p)) == 1
    assert behind(p, 45).status_code == 200                  # later again: told again
    settle()
    assert len(notices(p)) == 2


def test_0_says_on_time_again(p, approved):
    booking = appointment(p)
    assert behind(p, 30).status_code == 200
    assert behind(p, 0).status_code == 200
    assert delay_of(p, booking) is None
    assert seen_by(p, "pat", booking)["clinic_delay"] is None
    with tenant_transaction(p.clinic.ctx):
        row = Booking.objects.get(public_id=booking)
        last = BookingEvent.objects.filter(booking__public_id=booking).order_by("seq").last()
    assert last is not None
    assert row.clinic_delay_at is None and last.event_type == "clinic_delay_off"
    settle()
    assert notices(p) == []        # it was taken back before the worker ran: nothing is sent


def test_only_today_and_only_appointments_still_to_see(p):
    today = appointment(p)
    tomorrow = appointment(p, starts_in=dt.timedelta(hours=30))
    seen = appointment(p, starts_in=dt.timedelta(minutes=-20))
    assert p.post(f"bookings/{seen}/attendance", {"outcome": "attended"},
                  subject="ops").status_code == 200
    assert json.loads(behind(p, 20).content)["changed"] == 1
    assert delay_of(p, today) == 20
    assert delay_of(p, tomorrow) is None and delay_of(p, seen) is None


def test_not_a_request_the_clinic_has_not_confirmed(p):
    waiting = appointment(p, confirm=False)
    assert json.loads(behind(p, 20).content)["changed"] == 0
    assert delay_of(p, waiting) is None


def test_another_doctors_patients_are_untouched(p):
    booking = appointment(p)
    assert json.loads(behind(p, 20, subject="doc2").content)["changed"] == 0
    assert delay_of(p, booking) is None


@pytest.mark.parametrize("minutes", [15, -10, 120, "20", True, None, 20.0])
def test_only_the_offered_minutes_are_accepted(p, minutes):
    appointment(p)
    assert behind(p, minutes).status_code == 422


def test_only_doctors_may_say_it(p):
    appointment(p)
    for who in ("pat", "ops"):
        assert behind(p, 20, subject=who).status_code == 403


def test_until_the_event_is_approved_it_is_shown_but_nobody_is_messaged(p):
    give_email(p)
    assert switch(p, True).status_code == 200
    booking = appointment(p)
    settle()
    before = QueuedEmail.objects.count()
    assert behind(p, 30).status_code == 200
    settle()
    assert seen_by(p, "pat", booking)["clinic_delay"]["minutes"] == 30
    assert notices(p) == [] and QueuedEmail.objects.count() == before
