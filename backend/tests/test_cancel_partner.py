# ruff: noqa: F811  (pytest fixtures imported from test_bookingflow are named as arguments)
"""An appointment cancelled while the clinic's booking system is involved (GHE-12 WF-T27,
DEV-589): what has not been sent is never sent, and where the system may already hold the
appointment, a person at the clinic is told to cancel it there."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.connector.adapters import Outcome
from modules.connector.models import ExternalOperation
from modules.scheduling import api as scheduling
from modules.workflow import api as workflow
from tests.test_bookingflow import (  # noqa: F401 - fixtures
    dev_login,
    flow,
    only_this_module_listens,
    partner,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
KIND = "tell_cancelled"


@pytest.fixture(autouse=True)
def queue_listens(only_this_module_listens):
    workflow.register_subscribers()


def asked(flow, *, sent=True):
    booking = flow.request()
    flow.pump()
    assert flow.ask(booking).status_code == 200
    if sent:
        flow.work()                                  # received, not yet confirmed
    return booking


def cancel(flow, booking):
    r = flow.web.post(f"bookings/{booking}/cancel", {}, subject="desk")
    assert r.status_code == 200, r.content
    flow.pump()


def to_tell(flow):
    r = flow.web.get("staff/work", subject="desk")
    assert r.status_code == 200, r.content
    return [i for i in r.json()["items"] if i["kind"] == KIND]


def state(flow, booking):
    (op,) = flow.operations(booking)
    return op["state"]


def test_a_question_not_yet_sent_is_never_sent(flow):
    booking = asked(flow, sent=False)
    cancel(flow, booking)
    flow.work()
    flow.work(minutes=60)
    (op,) = flow.operations(booking)
    assert (op["state"], op["attempts"], op["sent_at"]) == ("withdrawn", 0, None)
    assert to_tell(flow) == []                       # the system never heard of it


def test_one_the_system_already_has_becomes_work_for_a_person(flow):
    booking = asked(flow)
    cancel(flow, booking)
    (item,) = to_tell(flow)
    flow.work(minutes=5)                             # the system confirms after all
    assert flow.status(booking) == "cancelled"
    assert [i["id"] for i in to_tell(flow)] == [item["id"]]      # still to be told


def test_so_does_one_the_system_had_confirmed(flow):
    booking = asked(flow)
    flow.work(minutes=5)
    assert flow.status(booking) == "confirmed"
    cancel(flow, booking)
    assert len(to_tell(flow)) == 1


def test_and_one_whose_answer_was_lost(flow):
    booking = asked(flow, sent=False)
    with tenant_transaction(flow.ctx):
        ExternalOperation.objects.filter(subject_ref=booking).update(request={"sim": "timeout"})
    flow.work()
    assert state(flow, booking) == "unknown"
    cancel(flow, booking)
    assert len(to_tell(flow)) == 1


def test_a_moved_appointment_counts_for_the_old_time(flow):
    booking = asked(flow)
    moved = flow.web.post(f"bookings/{booking}/reschedule",
                          {"slot": flow.web.slots[1]["public_id"]}, subject="desk")
    assert moved.status_code in (200, 201), moved.content
    flow.pump()
    assert len(to_tell(flow)) == 1


def test_nothing_to_tell_when_the_system_then_refuses(flow, partner):
    booking = asked(flow)
    cancel(flow, booking)
    partner.ledger = dict.fromkeys(partner.ledger, Outcome.REJECTED)
    flow.work(minutes=5)
    assert state(flow, booking) == "rejected"
    assert to_tell(flow) == []


def test_the_item_says_which_appointment_and_never_who(flow):
    booking = asked(flow)
    cancel(flow, booking)
    (item,) = to_tell(flow)
    assert item["appointment"]["when"] and item["appointment"]["service"]
    with tenant_transaction(flow.ctx):
        person = scheduling.get_booking(booking)["person_ref"]
    assert person not in json.dumps(item) and booking not in json.dumps(item)


def test_a_try_that_never_arrived_is_not_sent_again_after_cancelling(flow, partner):
    booking = asked(flow, sent=False)
    with tenant_transaction(flow.ctx):
        ExternalOperation.objects.filter(subject_ref=booking).update(request={"sim": "down"})
    flow.work()                                      # refused at the door: waiting to retry
    sent_before = len(partner.calls)
    cancel(flow, booking)
    flow.work(minutes=60)
    assert state(flow, booking) == "withdrawn" and len(partner.calls) == sent_before
    assert to_tell(flow) == []


def test_no_record_at_the_system_does_not_send_a_cancelled_one_again(flow, partner):
    booking = asked(flow, sent=False)
    with tenant_transaction(flow.ctx):
        ExternalOperation.objects.filter(subject_ref=booking).update(
            request={"sim": "timeout_lost"})
    flow.work()                                      # no answer: nobody knows if it arrived
    cancel(flow, booking)
    flow.work(minutes=60)                            # the system says it has no record
    flow.work(minutes=120)
    assert state(flow, booking) == "withdrawn"
    assert [what for what, _ in partner.calls].count("submit") == 1


def test_staff_say_they_have_told_the_system(flow):
    cancel(flow, asked(flow))
    (item,) = to_tell(flow)
    url = f"staff/work/{item['id']}/partner-told"
    assert flow.web.post(url, {}, subject="pat").status_code == 403
    assert flow.web.post(url, {}, subject="desk").status_code == 200
    assert to_tell(flow) == []
    assert flow.web.post(url, {}, subject="desk").status_code == 409


def test_a_clinic_without_a_booking_system_gets_no_such_work():
    from tests.test_bookingflow import Flow

    plain = Flow(system="")
    booking = plain.request()
    plain.pump()
    cancel(plain, booking)
    assert to_tell(plain) == []


# ------------------------------------------------------------------ DEV-649: sending the cancel
def send(flow, item, who="desk"):
    return flow.web.post(f"staff/work/{item['id']}/send-cancel", {}, subject=who)


def cancels(flow, booking):
    with tenant_transaction(flow.ctx):
        asked_ref = ExternalOperation.objects.get(subject_ref=booking).public_id
        return list(ExternalOperation.objects.filter(subject_ref=asked_ref,
                                                     operation_type="booking.cancel"))


def test_staff_send_the_system_a_cancellation_and_its_own_answer_closes_the_work(flow, partner):
    """WF-T27: the cancellation goes to the partner through the connector; only the partner
    confirming it closes the job."""
    booking = asked(flow)
    cancel(flow, booking)
    (item,) = to_tell(flow)
    assert send(flow, item, who="pat").status_code == 403
    r = send(flow, item)
    assert r.status_code == 200, r.content
    (op,) = cancels(flow, booking)
    assert op.request["booking_ref"] == booking and op.request["partner_ref"]
    with tenant_transaction(flow.ctx):
        person = scheduling.get_booking(booking)["person_ref"]
    assert person not in json.dumps(op.request)                    # references only
    flow.work()                                                    # sent: received, not done
    assert to_tell(flow)[0]["appointment"]["cancel_state"] in ("sent", "accepted")
    flow.work(minutes=5)                                           # the system confirms
    flow.pump()
    assert to_tell(flow) == []
    assert send(flow, item).status_code == 409                     # nothing left to send


def test_sending_twice_sends_once(flow):
    booking = asked(flow)
    cancel(flow, booking)
    (item,) = to_tell(flow)
    assert send(flow, item).status_code == 200
    assert send(flow, item).status_code == 200
    assert len(cancels(flow, booking)) == 1


def test_a_refused_cancellation_leaves_the_work_with_a_person(flow, partner):
    booking = asked(flow)
    cancel(flow, booking)
    (item,) = to_tell(flow)
    send(flow, item)
    with tenant_transaction(flow.ctx):
        ExternalOperation.objects.filter(operation_type="booking.cancel").update(
            request={"sim": "reject", "booking_ref": booking})
    flow.work()
    flow.pump()
    assert [i["id"] for i in to_tell(flow)] == [item["id"]]
    assert flow.web.post(f"staff/work/{item['id']}/partner-told", {},
                         subject="desk").status_code == 200
