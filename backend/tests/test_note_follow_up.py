"""The doctor's follow-up on a note (DEV-736): "come back in N days", optionally for one of the
clinic's own bookable services, with a short reason. Changed only while a draft, signed with the
note, stored encrypted, carried into a correction, shown to the patient with a date and the
service so they can book it."""
import datetime as dt

import pytest
from django.db import connection

from foundation import dispatch
from foundation.cell_context import tenant_transaction
from foundation.models import OutboxEvent
from foundation.outbox import relay_once
from modules.catalog.models import Service
from modules.clinicalnote.jobs import follow_up_reminders_all_tenants
from modules.comms import api as comms
from tests.test_api import book
from tests.test_clinical_notes import TEXT, TEXT2, backdate, body, step
from tests.test_clinical_notes import clinic as clinic  # noqa: F401  (the fixture)
from tests.test_clinical_notes import on as on  # noqa: F401  (the autouse switch)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def create(clinic, **extra):
    return clinic.post("clinician/notes", {"patient": clinic.person, "note_date": "2026-11-16",
                                           "body": TEXT, **extra}, subject="doc")


def opened(clinic, note):
    return body(clinic.get(f"clinician/notes/{note}", subject="doc"))["note"]


def ask(clinic, **extra):
    return {"in_days": 14, "service": clinic.clinic.service, **extra}


def test_the_follow_up_is_signed_with_the_note_and_shown_to_the_patient_with_a_date(clinic):
    r = create(clinic, follow_up=ask(clinic, reason="Check the leg and the cast"))
    assert r.status_code == 201, r.content
    note = body(r)["note"]["id"]
    got = opened(clinic, note)
    assert got["has_follow_up"] is True
    assert got["follow_up"] == {"in_days": 14, "service": clinic.clinic.service,
                                "service_name": "General check-up",
                                "reason": "Check the leg and the cast",
                                "due_date": "2026-11-30"}               # visit day + 14
    step(clinic, note, "edit", body=TEXT2)                              # not given: kept
    assert opened(clinic, note)["follow_up"]["in_days"] == 14
    step(clinic, note, "edit", body=TEXT2, follow_up={"in_days": 7})   # no service: only a date
    assert opened(clinic, note)["follow_up"] == {"in_days": 7, "due_date": "2026-11-23"}
    step(clinic, note, "edit", body=TEXT2, follow_up=ask(clinic))
    step(clinic, note, "sign")
    assert step(clinic, note, "edit", body=TEXT, follow_up={}).status_code == 409   # signed
    new = body(step(clinic, note, "amend", reason="clarification"))["note"]["id"]
    assert opened(clinic, new)["follow_up"]["service"] == clinic.clinic.service  # kept
    assert clinic.get(f"my/notes/{note}", subject="pat").status_code == 404   # not before 24h
    backdate(clinic, note, 25)
    mine = body(clinic.get(f"my/notes/{note}", subject="pat"))["note"]["follow_up"]
    assert mine == {"in_days": 14, "service": clinic.clinic.service,
                    "service_name": "General check-up", "due_date": "2026-11-30"}


def test_no_follow_up_is_an_empty_one(clinic):
    note = body(create(clinic))["note"]["id"]
    got = opened(clinic, note)
    assert got["follow_up"] == {} and got["has_follow_up"] is False
    step(clinic, note, "edit", body=TEXT, follow_up=ask(clinic))
    step(clinic, note, "edit", body=TEXT, follow_up={})                 # taken off again
    assert opened(clinic, note)["follow_up"] == {}


@pytest.mark.parametrize("bad", [
    {"in_days": 0},
    {"in_days": 366},                               # more than a year: a typing slip
    {"in_days": "14"},                              # a number as text
    {"in_days": True},
    {"in_days": 14.5},
    {"reason": "no days"},                          # the days are needed
    {"in_days": 14, "when": "soon"},                # not part of a follow-up
    {"in_days": 14, "reason": "x" * 201},
    {"in_days": 14, "reason": "bad\ntext"},
    {"in_days": 14, "service": "svc_made_up"},      # not one of the clinic's services
    {"in_days": 14, "service": "a b"},
    [14],                                           # not an object
])
def test_bad_follow_ups_are_refused(clinic, bad):
    r = create(clinic, follow_up=bad)
    assert r.status_code == 422, bad
    assert "follow_up" in r.content.decode()


def test_a_service_nobody_can_book_is_refused_and_one_taken_off_later_is_not_offered(clinic):
    note = body(create(clinic, follow_up=ask(clinic)))["note"]["id"]
    step(clinic, note, "sign")
    with tenant_transaction(clinic.clinic.ctx):
        Service.objects.filter(public_id=clinic.clinic.service).update(listing_state="draft")
    assert create(clinic, follow_up=ask(clinic)).status_code == 422
    backdate(clinic, note, 25)
    mine = body(clinic.get(f"my/notes/{note}", subject="pat"))["note"]["follow_up"]
    assert mine == {"in_days": 14, "due_date": "2026-11-30"}            # the date stays


def test_the_follow_up_is_stored_only_as_ciphertext(clinic):
    create(clinic, follow_up=ask(clinic, reason="Check the leg and the cast"))
    with connection.cursor() as cur:
        cur.execute("select follow_up_enc from clinicalnote_clinicalnote")
        stored = " ".join(row[0] for row in cur.fetchall())
    assert stored and "leg" not in stored and "in_days" not in stored


# ------------------------------------------------------------- the desk's list (DEV-737)
def desk(clinic, subject="ops"):
    return clinic.get("staff/follow-ups", subject=subject)


def signed_with_follow_up(clinic, ago, in_days, **extra):
    """A note signed `ago` days back (the visit date) asking to come back in `in_days` days."""
    day = (dt.date.today() - dt.timedelta(days=ago)).isoformat()
    r = clinic.post("clinician/notes", {"patient": clinic.person, "note_date": day, "body": TEXT,
                                        "follow_up": {"in_days": in_days, **extra}}, subject="doc")
    note = body(r)["note"]["id"]
    assert step(clinic, note, "sign").status_code == 200
    return note


def test_the_desk_sees_a_missed_follow_up_without_the_reason_until_it_is_booked(clinic):
    note = signed_with_follow_up(clinic, 20, 14, service=clinic.clinic.service,
                                 reason="Check the leg and the cast")
    r = desk(clinic)
    assert r.status_code == 200, r.content
    rows = body(r)["follow_ups"]
    assert [x["note"] for x in rows] == [note]
    row = rows[0]
    assert row["overdue"] is True and row["service_name"] == "General check-up"
    assert "patient_name" in row and "doctor_name" in row and row["in_days"] == 14
    assert "leg" not in r.content.decode()                      # the reason is clinical
    assert desk(clinic, "pat").status_code == 403
    assert desk(clinic, "doc").status_code == 403               # the desk's list
    assert book(clinic, clinic.slots[0]["public_id"]).status_code == 201   # a later visit
    assert body(desk(clinic))["follow_ups"] == []


def test_a_follow_up_far_ahead_is_not_listed_yet(clinic):
    signed_with_follow_up(clinic, 0, 30)
    soon = signed_with_follow_up(clinic, 0, 5)                  # within a week: listed, not late
    rows = body(desk(clinic))["follow_ups"]
    assert [(x["note"], x["overdue"]) for x in rows] == [(soon, False)]


def test_the_desk_closes_a_follow_up_with_a_reason_once(clinic):
    note = signed_with_follow_up(clinic, 20, 7)
    close = f"staff/follow-ups/{note}/close"
    assert clinic.post(close, {"reason": "whenever"}, subject="ops").status_code == 422
    assert clinic.post(close, {"reason": "not_needed"}, subject="pat").status_code == 403
    assert clinic.post(close, {"reason": "could_not_reach"}, subject="ops").status_code == 200
    assert body(desk(clinic))["follow_ups"] == []
    assert clinic.post(close, {"reason": "not_needed"}, subject="ops").status_code == 409


# ------------------------------------------------------------- the patient's reminder (DEV-738)
def remind():
    return follow_up_reminders_all_tenants()


def reminders(clinic):
    for _ in range(3):
        relay_once(dispatch.dispatch)
    notices = body(clinic.get("notifications", subject="pat"))["notifications"]
    return [n for n in notices if n["kind"] == "follow_up_reminder"]


def test_the_patient_is_reminded_once_with_the_date_and_service_never_the_reason(clinic):
    comms.register_subscribers()
    note = signed_with_follow_up(clinic, 10, 12, service=clinic.clinic.service,
                                 reason="Check the leg and the cast")       # due in 2 days
    assert remind() == 0                        # the patient cannot see the note yet (24 hours)
    backdate(clinic, note, 25)
    assert remind() == 1
    assert remind() == 0                        # once only
    got = reminders(clinic)
    assert len(got) == 1
    assert "General check-up" in got[0]["body"] and "leg" not in got[0]["body"]
    with tenant_transaction(clinic.clinic.ctx):
        event = OutboxEvent.objects.filter(event_type="note.follow_up_due.v1").get()
    assert set(event.payload) == {"person_ref", "organization_ref"}     # never the note's id


def test_no_reminder_when_booked_closed_or_still_far_off(clinic):
    far = signed_with_follow_up(clinic, 0, 14)                      # due in 14 days: not yet
    booked = signed_with_follow_up(clinic, 10, 12)
    closed = signed_with_follow_up(clinic, 10, 12)
    for note in (far, booked, closed):
        backdate(clinic, note, 25)
    assert book(clinic, clinic.slots[0]["public_id"]).status_code == 201
    clinic.post(f"staff/follow-ups/{closed}/close", {"reason": "not_needed"}, subject="ops")
    assert remind() == 0


def test_a_missed_follow_up_visit_puts_the_patient_back_on_the_desk_list_and_reminds(clinic):
    from modules.scheduling.models import Attendance, Booking

    note = signed_with_follow_up(clinic, 10, 12)
    backdate(clinic, note, 25)
    r = book(clinic, clinic.slots[0]["public_id"])
    assert r.status_code == 201, r.content
    assert body(desk(clinic))["follow_ups"] == [] and remind() == 0       # booked
    with tenant_transaction(clinic.clinic.ctx):
        Booking.objects.filter(public_id=body(r)["booking"]["id"]).update(
            attendance=Attendance.NO_SHOW)                                # the patient did not come
    rows = body(desk(clinic))["follow_ups"]
    assert [(x["note"], x["missed_visit"]) for x in rows] == [(note, True)]
    assert remind() == 1


# ------------------------------------------------------ booking the follow-up itself (DEV-740)
def book_follow_up(clinic, note, slot=None):
    from tests.test_api import new_key

    slot = slot or clinic.slots[0]["public_id"]
    return clinic.post("bookings", {"slot": slot, "follow_up_note": note}, subject="pat",
                       key=new_key())


def test_a_follow_up_booking_is_linked_to_its_note_and_the_doctor_sees_the_visit_day(clinic):
    note = signed_with_follow_up(clinic, 20, 14, service=clinic.clinic.service)
    assert clinic.add_times(clinic.doc).status_code == 201
    slot = next(s["id"] for s in clinic.open_slots()
                if s["provider"] and s["provider"]["id"] == clinic.doc)
    r = book_follow_up(clinic, note, slot)
    assert r.status_code == 201, r.content
    booking = body(r)["booking"]
    assert booking["follow_up_note"] == note
    assert body(desk(clinic))["follow_ups"] == []                 # booked: off the desk's list
    assert clinic.post(f"bookings/{booking['id']}/confirm", subject="ops").status_code == 200
    row = next(a for a in clinic.schedule() if a["id"] == booking["id"])
    assert row["follow_up_note"] == note
    assert row["follow_up_of"] == (dt.date.today() - dt.timedelta(days=20)).isoformat()


def test_a_follow_up_is_booked_once_and_the_note_says_when(clinic):
    from modules.scheduling.models import Attendance, Booking

    note = signed_with_follow_up(clinic, 20, 14, service=clinic.clinic.service)
    backdate(clinic, note, 25)                                  # past the patient's delay
    first = book_follow_up(clinic, note)
    assert first.status_code == 201, first.content
    booked = body(clinic.get(f"my/notes/{note}", subject="pat"))["note"]["follow_up"]["booked"]
    assert booked["id"] == body(first)["booking"]["id"] and booked["status"] == "requested"
    again = book_follow_up(clinic, note, clinic.slots[1]["public_id"])
    assert again.status_code == 422 and "follow_up_note" in again.content.decode()
    with tenant_transaction(clinic.clinic.ctx):                 # missed: may book again
        Booking.objects.filter(public_id=booked["id"]).update(attendance=Attendance.NO_SHOW)
    after = body(clinic.get(f"my/notes/{note}", subject="pat"))["note"]["follow_up"]
    assert "booked" not in after
    assert book_follow_up(clinic, note, clinic.slots[1]["public_id"]).status_code == 201


def test_a_booking_cannot_claim_a_follow_up_that_is_closed_missing_or_absent(clinic):
    closed = signed_with_follow_up(clinic, 20, 7)
    clinic.post(f"staff/follow-ups/{closed}/close", {"reason": "not_needed"}, subject="ops")
    no_follow_up = body(create(clinic))["note"]["id"]
    step(clinic, no_follow_up, "sign")
    for bad in (closed, no_follow_up, "NoSuchNote000000000000"):
        r = book_follow_up(clinic, bad)
        assert r.status_code == 422 and "follow_up_note" in r.content.decode(), bad


# ------------------------------------------------------ the follow-up visit's own note (DEV-741)
def follow_up_note(clinic, earlier, ago=0, **extra):
    day = (dt.date.today() - dt.timedelta(days=ago)).isoformat()
    return clinic.post("clinician/notes", {"patient": clinic.person, "note_date": day,
                                           "body": TEXT2, "follows_up": earlier, **extra},
                       subject="doc")


def test_the_follow_up_visit_note_points_back_and_the_first_visit_lists_it(clinic):
    first = signed_with_follow_up(clinic, 20, 14, service=clinic.clinic.service)
    r = follow_up_note(clinic, first, ago=6)
    assert r.status_code == 201, r.content
    second = body(r)["note"]["id"]
    got = opened(clinic, second)
    first_day = (dt.date.today() - dt.timedelta(days=20)).isoformat()
    assert got["follows_up"] == first and got["follows_up_date"] == first_day
    assert opened(clinic, first)["followed_up_by"] == []          # a draft does not count yet
    assert [x["note"] for x in body(desk(clinic))["follow_ups"]] == [first]
    step(clinic, second, "sign")
    assert [x["id"] for x in opened(clinic, first)["followed_up_by"]] == [second]
    assert body(desk(clinic))["follow_ups"] == []                  # the follow-up happened
    new = body(step(clinic, second, "amend", reason="clarification"))["note"]["id"]
    assert opened(clinic, new)["follows_up"] == first              # kept in the correction
    backdate(clinic, first, 25)
    backdate(clinic, second, 25)
    mine = body(clinic.get(f"my/notes/{second}", subject="pat"))["note"]
    assert mine["follows_up_date"] == first_day
    assert [x["id"] for x in body(clinic.get(f"my/notes/{first}", subject="pat"))["note"][
        "followed_up_by"]] == [second]


def test_a_note_can_follow_up_only_an_earlier_signed_visit_of_the_same_patient(clinic):
    draft_only = body(create(clinic))["note"]["id"]                  # not signed
    later = signed_with_follow_up(clinic, 0, 7)                      # dated today
    for bad, ago in ((draft_only, 0), (later, 3), ("NoSuchNote000000000000", 0), (42, 0)):
        r = follow_up_note(clinic, bad, ago=ago)
        assert r.status_code == 422 and "follows_up" in r.content.decode(), bad


# ------------------------------------------- the patient's episode view needs the link (DEV-743)
def test_the_patient_list_carries_the_link_but_a_guardian_never_learns_of_a_kept_note(clinic):
    from tests.test_clinical_notes import G, _child_of_guardian, _years_ago, mine

    _child_of_guardian(clinic, _years_ago(10))
    first = signed_with_follow_up(clinic, 10, 7)
    second = body(follow_up_note(clinic, first, ago=3))["note"]["id"]
    step(clinic, second, "sign")
    backdate(clinic, first, 25)
    backdate(clinic, second, 25)
    shown = {n["id"]: n for n in body(mine(clinic, G))["notes"]}
    assert shown[second]["follows_up"] == first
    step(clinic, first, "guardian", hidden=True)                  # the first visit kept from them
    shown = {n["id"]: n for n in body(mine(clinic, G))["notes"]}
    assert first not in shown
    assert shown[second]["follows_up"] is None and shown[second]["follows_up_date"] is None
    got = body(clinic.get(f"my/notes/{second}", subject=G))["note"]
    assert got["follows_up"] is None and got["follows_up_date"] is None
