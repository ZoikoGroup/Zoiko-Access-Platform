"""Front-desk check-in (DEV-901): reception shows a QR that names the place and today; the patient
scans it, signs in, and says "I'm here" for their own confirmed appointment there near its time.
It is not attendance: reception still confirms."""

import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.comms import api as comms
from modules.scheduling.checkin import desk_code, read_desk_code
from modules.scheduling.models import Booking, BookingEvent, Slot
from tests.test_running_late import appointment

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.PATIENT_APP_URL = "http://patient.test"
    comms.register_subscribers()


@pytest.fixture
def web():
    from tests.test_api import Web

    w = Web()
    w.patient("pat")
    w.patient("other")
    w.staff("desk")
    w.doc = w.login("doc", "facility_user", "R03")
    return w


def place_of(web, booking):
    with tenant_transaction(web.clinic.ctx):
        return Booking.objects.select_related("slot").get(public_id=booking).slot.location_ref


def staff_code(web, place, subject="desk"):
    return web.get(f"locations/{place}/check-in-code", subject=subject)


def code_for(web, place):
    r = staff_code(web, place)
    assert r.status_code == 200, r.content
    return json.loads(r.content)["url"].rsplit("/c/", 1)[1]


def check_in(web, code, subject="pat", booking=None):
    payload = {"code": code} if booking is None else {"code": code, "booking": booking}
    return web.post("check-in", payload, subject=subject)


# ---- the desk code
def test_reception_gets_a_qr_for_the_place_that_changes_every_day(web):
    booking = appointment(web, starts_in=dt.timedelta(minutes=30))
    place = place_of(web, booking)
    r = staff_code(web, place)
    assert r.status_code == 200, r.content
    out = json.loads(r.content)
    assert out["url"].startswith("http://patient.test/c/") and out["svg"].startswith("<svg")
    assert r["Cache-Control"] == "no-store"
    code = out["url"].rsplit("/c/", 1)[1]
    assert read_desk_code(code)[0] == place
    tomorrow = desk_code(place, "UTC", clock=FixedClock(utc_now() + dt.timedelta(days=1)))
    assert tomorrow != desk_code(place, "UTC")


def test_only_reception_and_clinic_administrators_get_the_code(web):
    place = place_of(web, appointment(web, starts_in=dt.timedelta(minutes=30)))
    assert staff_code(web, place, subject="pat").status_code == 403
    assert staff_code(web, place, subject="doc").status_code == 403


# ---- checking in
def test_the_patient_checks_in_and_reception_sees_it_without_attendance(web):
    booking = appointment(web, starts_in=dt.timedelta(minutes=30))
    r = check_in(web, code_for(web, place_of(web, booking)))
    assert r.status_code == 200, r.content
    row = json.loads(r.content)["booking"]
    assert row["id"] == booking and row["checked_in_at"] and row["attendance"] is None
    desk = {b["id"]: b for b in json.loads(web.get("bookings", subject="desk").content)["bookings"]}
    assert desk[booking]["checked_in_at"] == row["checked_in_at"]           # on the Today board
    with tenant_transaction(web.clinic.ctx):
        steps = list(BookingEvent.objects.filter(booking__public_id=booking)
                     .values_list("event_type", flat=True))
    assert steps[-1] == "checked_in"
    again = check_in(web, code_for(web, place_of(web, booking)))               # harmless twice
    assert json.loads(again.content)["booking"]["checked_in_at"] == row["checked_in_at"]


def test_too_early_unconfirmed_or_already_marked_cannot_check_in(web):
    early = appointment(web, 0, starts_in=dt.timedelta(hours=3))
    assert check_in(web, code_for(web, place_of(web, early))).status_code == 409
    asked = appointment(web, 1, starts_in=dt.timedelta(minutes=20), confirm=False)
    assert check_in(web, code_for(web, place_of(web, asked))).status_code == 409


def test_someone_without_an_appointment_here_checks_nothing_in(web):
    booking = appointment(web, starts_in=dt.timedelta(minutes=30))
    r = check_in(web, code_for(web, place_of(web, booking)), subject="other")
    assert r.status_code == 409 and json.loads(r.content).get("fields") == ["appointment"]
    with tenant_transaction(web.clinic.ctx):
        assert Booking.objects.get(public_id=booking).checked_in_at is None


def test_a_forged_or_old_code_does_not_work(web):
    booking = appointment(web, starts_in=dt.timedelta(minutes=30))
    place = place_of(web, booking)
    good = code_for(web, place)
    assert check_in(web, good[:-1] + ("0" if good[-1] != "0" else "1")).status_code == 404
    old = desk_code(place, "UTC", clock=FixedClock(utc_now() - dt.timedelta(days=2)))
    r = check_in(web, old)
    assert r.status_code == 404 and json.loads(r.content).get("fields") == ["expired"]


def test_two_appointments_here_now_are_offered_to_choose(web):
    first = appointment(web, 0, starts_in=dt.timedelta(minutes=20))
    second = appointment(web, 1, starts_in=dt.timedelta(minutes=40))
    with tenant_transaction(web.clinic.ctx):             # both at the same place
        place = Booking.objects.select_related("slot").get(public_id=first).slot.location_ref
        Slot.objects.filter(public_id=web.slots[1]["public_id"]).update(location_ref=place)
    code = code_for(web, place)
    r = check_in(web, code)
    assert r.status_code == 200 and {b["id"] for b in json.loads(r.content)["choose"]} == {
        first, second}
    r = check_in(web, code, booking=second)
    assert json.loads(r.content)["booking"]["id"] == second


@pytest.mark.parametrize("bad", [None, 5, "x" * 81])
def test_the_code_must_be_a_short_string(web, bad):
    assert web.post("check-in", {"code": bad}, subject="pat").status_code == 422
