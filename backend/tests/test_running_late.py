""""I'm running late" (DEV-895): the patient tells the clinic they will be about N minutes late to
a confirmed appointment near its start; the clinic sees it on its Today board. Nothing else
changes."""

import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.comms import api as comms
from modules.scheduling.models import Booking, BookingEvent, Slot
from tests.test_api import Web, book

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    comms.register_subscribers()


@pytest.fixture
def web():
    w = Web()
    w.patient("pat")
    w.staff("desk")
    w.doc = w.login("doc", "facility_user", "R03")
    return w


def appointment(web, index=0, starts_in=dt.timedelta(hours=1), confirm=True):
    """A booking for slot `index`, by default confirmed, starting `starts_in` from now."""
    r = book(web, web.slots[index]["public_id"], subject="pat")
    assert r.status_code == 201
    booking = json.loads(r.content)["booking"]["id"]
    if confirm:
        assert web.post(f"bookings/{booking}/confirm", subject="desk").status_code == 200
    start = dt.datetime.now(dt.timezone.utc).replace(microsecond=0) + starts_in
    with tenant_transaction(web.clinic.ctx):
        Slot.objects.filter(public_id=web.slots[index]["public_id"]).update(
            starts_at=start, ends_at=start + dt.timedelta(minutes=30))
    return booking


def late(web, booking, minutes, subject="pat"):
    return web.post(f"bookings/{booking}/running-late", {"minutes": minutes}, subject=subject)


def seen_by(web, subject, booking):
    rows = json.loads(web.get("bookings", subject=subject).content)["bookings"]
    return {b["id"]: b for b in rows}[booking]


def steps(web, booking):
    with tenant_transaction(web.clinic.ctx):
        return list(BookingEvent.objects.filter(booking__public_id=booking)
                    .order_by("seq").values_list("event_type", "source"))


def test_the_patient_says_they_are_running_late_and_the_clinic_sees_it(web):
    booking = appointment(web)
    r = late(web, booking, 20)
    assert r.status_code == 200, r.content
    said = json.loads(r.content)["booking"]["running_late"]
    assert said["minutes"] == 20 and said["said_at"]
    assert seen_by(web, "desk", booking)["running_late"]["minutes"] == 20     # the Today board
    assert seen_by(web, "pat", booking)["running_late"]["minutes"] == 20      # and the patient
    assert steps(web, booking)[-1] == ("running_late", "patient")
    # The appointment itself is unchanged: still confirmed, still at its time, nobody marked.
    row = seen_by(web, "desk", booking)
    assert (row["status"], row["attendance"]) == ("confirmed", None)


def test_saying_it_again_changes_nothing_and_0_takes_it_back(web):
    booking = appointment(web)
    assert late(web, booking, 30).status_code == 200
    assert late(web, booking, 30).status_code == 200
    assert [s for s, _ in steps(web, booking)].count("running_late") == 1
    assert late(web, booking, 45).status_code == 200                        # a new estimate
    r = late(web, booking, 0)
    assert r.status_code == 200
    assert json.loads(r.content)["booking"]["running_late"] is None
    with tenant_transaction(web.clinic.ctx):
        row = Booking.objects.get(public_id=booking)
    assert (row.running_late_minutes, row.running_late_at) == (None, None)
    assert steps(web, booking)[-1][0] == "running_late_off"


@pytest.mark.parametrize("minutes", [15, -10, 61, 600, "20", True, None, 20.0])
def test_only_the_offered_minutes_are_accepted(web, minutes):
    booking = appointment(web)
    assert late(web, booking, minutes).status_code == 422


@pytest.mark.parametrize("starts_in", [dt.timedelta(hours=5), dt.timedelta(hours=-2)])
def test_only_near_the_start_time(web, starts_in):
    booking = appointment(web, starts_in=starts_in)
    assert late(web, booking, 10).status_code == 409


def test_not_for_a_request_the_clinic_has_not_confirmed(web):
    booking = appointment(web, confirm=False)
    assert late(web, booking, 10).status_code == 409


def test_not_once_the_clinic_has_recorded_whether_they_came(web):
    booking = appointment(web, starts_in=dt.timedelta(minutes=-10))
    assert web.post(f"bookings/{booking}/attendance", {"outcome": "attended"},
                    subject="desk").status_code == 200
    assert late(web, booking, 10).status_code == 409


def test_reception_may_record_it_for_a_patient_who_phoned(web):
    booking = appointment(web)
    assert late(web, booking, 10, subject="desk").status_code == 200
    assert steps(web, booking)[-1] == ("running_late", "clinic")


def test_nobody_else_may_say_it(web):
    booking = appointment(web)
    web.patient("someone-else")
    assert late(web, booking, 10, subject="someone-else").status_code in (403, 404)
    assert late(web, booking, 10, subject="doc").status_code == 403         # not the doctor's call
    assert seen_by(web, "desk", booking)["running_late"] is None
