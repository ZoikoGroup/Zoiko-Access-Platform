"""The standard journeys move on by themselves as their referral or waiting-list entry carries on
(DEV-407, decided 30 Nov 2026: the source module's record is the evidence). Forward only, one
state at a time, each with its own kind of evidence, as "system", once; never closing."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.orchestration.engine import advance_automatically
from modules.orchestration.models import Transition, WorkflowInstance
from modules.orchestration.subscribers import register_subscribers
from modules.scheduling.models import Slot
from tests.test_api import book
from tests.test_referral import Clinic2, issued
from tests.test_standard_journeys import in_use
from tests.test_waitlist import Waiting, deliver

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.WORKFLOW_CLINICAL_ENABLED = False
    register_subscribers()


def journey(practice):
    with tenant_transaction(practice.clinic.ctx):
        [j] = WorkflowInstance.objects.all()
        steps = list(Transition.objects.filter(instance=j).order_by("seq")
                     .values("from_state", "to_state", "actor_ref", "evidence", "note"))
        return j.state, j.entity_version, steps


# ------------------------------------------------------------------ referrals
def test_a_referral_seen_then_accepted_moves_its_journey_step_by_step():
    c = Clinic2()
    in_use(c, "referral")
    made = issued(c)
    deliver()
    assert c.post(f"referrals/{made['id']}/acknowledge", {}, subject="ops").status_code == 200
    deliver()
    state, _, steps = journey(c)
    assert state == "validated"
    assert steps[-1]["actor_ref"] == "system"
    assert steps[-1]["evidence"][0]["kind"] == "validation"
    assert steps[-1]["evidence"][0]["ref"] == made["id"] and "at" in steps[-1]["evidence"][0]
    assert c.decide(made["id"], "accepted").status_code == 200
    deliver()
    state, version, steps = journey(c)
    assert state == "accepted" and version == len(steps) == 3
    assert steps[-1]["evidence"][0]["kind"] == "acceptance_attestation"


def test_accepted_without_being_marked_seen_enters_seen_first_never_skipping_it():
    c = Clinic2()
    in_use(c, "referral")
    made = issued(c)
    deliver()
    assert c.decide(made["id"], "accepted").status_code == 200
    deliver()
    state, _, steps = journey(c)
    assert state == "accepted"
    assert [(s["from_state"], s["to_state"]) for s in steps] == [
        ("", "requested"), ("requested", "validated"), ("validated", "accepted")]
    assert [s["evidence"][0]["kind"] for s in steps[1:]] == ["validation", "acceptance_attestation"]


def test_a_declined_referral_cancels_its_journey_with_the_reason():
    c = Clinic2()
    in_use(c, "referral")
    made = issued(c)
    deliver()
    assert c.decide(made["id"], "declined", reason="Not our service").status_code == 200
    deliver()
    state, _, steps = journey(c)
    assert state == "cancelled"
    assert steps[-1]["evidence"][0]["kind"] == "cancellation_authorization"
    assert "declined" in steps[-1]["note"]


def test_more_information_needed_moves_nothing():
    c = Clinic2()
    in_use(c, "referral")
    made = issued(c)
    deliver()
    assert c.decide(made["id"], "needs_info", reason="Please send the ECG").status_code == 200
    deliver()
    assert journey(c)[0] == "requested"


def test_nothing_moves_backwards_closes_or_repeats():
    c = Clinic2()
    in_use(c, "referral")
    made = issued(c)
    deliver()
    c.decide(made["id"], "accepted")
    deliver()
    before = journey(c)
    with tenant_transaction(c.clinic.ctx):
        again = advance_automatically(definition_key="referral-journey", subject_ref=made["id"],
                                      to_state="validated", evidence_ref=made["id"])
        repeat = advance_automatically(definition_key="referral-journey", subject_ref=made["id"],
                                       to_state="accepted", evidence_ref=made["id"])
        closing = advance_automatically(definition_key="referral-journey",
                                        subject_ref=made["id"], to_state="closed",
                                        evidence_ref=made["id"])
    assert again is not None and repeat is not None and closing is None
    assert journey(c) == before                        # a person closes it, not an event


def test_a_blocked_journey_is_not_moved_by_an_event():
    c = Clinic2()
    in_use(c, "referral")
    made = issued(c)
    deliver()
    with tenant_transaction(c.clinic.ctx):
        WorkflowInstance.objects.update(state="blocked")
    c.decide(made["id"], "accepted")
    deliver()
    assert journey(c)[0] == "blocked"


# ------------------------------------------------------------------ the waiting list
def waiting_with_journey():
    w = Waiting()
    w.login("boss", "facility_user", "R13")
    in_use(w, "waitlist")
    assert w.join().status_code == 201
    deliver()
    return w


def test_an_offered_time_then_a_booking_then_attending_move_the_waiting_list_journey():
    w = waiting_with_journey()
    w.add_times(1)
    deliver()
    state, _, steps = journey(w)
    assert state == "accepted"                                   # "offered", through "checked"
    slot = w.free_slots()[0]["id"]
    booking = json.loads(book(w, slot, subject="pat").content)["booking"]["id"]
    deliver()
    state, _, steps = journey(w)
    assert state == "in_progress"                                # "booked"
    assert steps[-1]["evidence"][0] == {"kind": "work_start", "ref": booking}
    assert w.post(f"bookings/{booking}/confirm", subject="desk").status_code == 200
    with tenant_transaction(w.clinic.ctx):
        Slot.objects.filter(public_id=slot).update(starts_at="2020-01-01T10:00:00Z",
                                                   ends_at="2020-01-01T10:30:00Z")
    r = w.post(f"bookings/{booking}/attendance", {"outcome": "attended"}, subject="desk")
    assert r.status_code == 200, r.content
    deliver()
    state, version, steps = journey(w)
    assert state == "output_available" and version == len(steps)   # "attended"; not closed
    assert steps[-1]["evidence"][0]["ref"] == booking


def test_a_missed_appointment_moves_nothing():
    w = waiting_with_journey()
    w.add_times(1)
    slot = w.free_slots()[0]["id"]
    booking = json.loads(book(w, slot, subject="pat").content)["booking"]["id"]
    w.post(f"bookings/{booking}/confirm", subject="desk")
    deliver()
    with tenant_transaction(w.clinic.ctx):
        Slot.objects.filter(public_id=slot).update(starts_at="2020-01-01T10:00:00Z",
                                                   ends_at="2020-01-01T10:30:00Z")
    w.post(f"bookings/{booking}/attendance", {"outcome": "no_show"}, subject="desk")
    deliver()
    assert journey(w)[0] == "in_progress"


def test_leaving_the_waiting_list_cancels_its_journey():
    w = waiting_with_journey()
    entry = w.entries()[0]["id"]
    assert w.post(f"waitlist/{entry}/leave", subject="pat").status_code == 200
    deliver()
    state, _, steps = journey(w)
    assert state == "cancelled" and "left the list" in steps[-1]["note"]


# ------------------------------------------------------------------ a referral's booking (DEV-409)
def test_the_referred_patients_confirmed_booking_and_visit_move_the_referral_journey_on():
    c = Clinic2()
    in_use(c, "referral")
    made = issued(c)
    deliver()
    r = c.post(f"services/{c.cardiology}/slots", {
        "location": c.clinic.location, "first_local": "2027-11-01T09:00:00", "count": 2},
        subject="ops")
    assert r.status_code == 201, r.content
    slots = [s["id"] for s in json.loads(c.get(f"services/{c.cardiology}/slots",
                                              subject="pat").content)["slots"]]
    early = json.loads(book(c, slots[0], subject="pat").content)["booking"]["id"]
    assert c.post(f"bookings/{early}/confirm", subject="ops").status_code == 200
    deliver()
    assert journey(c)[0] == "requested"            # booked before the referral was accepted
    assert c.decide(made["id"], "accepted").status_code == 200
    booking = json.loads(book(c, slots[1], subject="pat").content)["booking"]["id"]
    assert c.post(f"bookings/{booking}/confirm", subject="ops").status_code == 200
    deliver()
    state, _, steps = journey(c)
    assert state == "in_progress"                                # "booked"
    assert steps[-1]["evidence"][0] == {"kind": "work_start", "ref": booking}
    with tenant_transaction(c.clinic.ctx):
        Slot.objects.filter(public_id=slots[1]).update(starts_at="2020-01-01T10:00:00Z",
                                                       ends_at="2020-01-01T10:30:00Z")
    done = c.post(f"bookings/{booking}/attendance", {"outcome": "attended"}, subject="ops")
    assert done.status_code == 200, done.content
    deliver()
    state, version, steps = journey(c)
    assert state == "output_available" and version == len(steps)   # "seen by the clinic"
