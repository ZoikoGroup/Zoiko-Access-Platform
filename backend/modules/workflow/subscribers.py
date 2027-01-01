"""Opens and closes work items from the events of the other modules.

Runs in the event-delivery worker, in the event's tenant. An event only says WHICH booking,
referral or conversation changed; everything else is read from the module here, so no personal
detail travels in an event. Each handler is safe to run twice.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from foundation.dispatch import subscribe, subscriptions
from foundation.errors import ErrorCode, ZoikoError
from foundation.outbox import PublishedEvent
from foundation.timeutil import utc_now
from modules.catalog import api as catalog
from modules.connector import api as connector
from modules.messaging import api as messaging
from modules.referral import api as referral
from modules.rights import api as rights
from modules.scheduling import api as scheduling

from .models import Kind, Status
from .services import close_item, open_item

CANCEL_TYPE = "booking.cancel"
BOOKING_CONSUMER = "workflow.booking_queue"
REFERRAL_CONSUMER = "workflow.referral_queue"
MESSAGE_CONSUMER = "workflow.message_queue"
RIGHTS_CONSUMER = "workflow.rights_queue"
PARTNER_CONSUMER = "workflow.partner_queue"
CONTACT_CONSUMER = "workflow.contact_queue"
EMERGENCY_CONSUMER = "workflow.emergency_queue"
EMERGENCY_REVIEW_HOURS = 24      # the administrator is asked to look within a day (DEV-797)


def _due(organization_ref: str) -> dt.datetime:
    """When work for this clinic is due: its own response target from now, counting only its opening
    hours when it has set them (DEV-367)."""
    return catalog.response_due(organization_ref, utc_now())


def _gone(exc: ZoikoError) -> None:
    """The booking, referral or thread no longer exists: nothing to open. Anything else is real."""
    if exc.code != ErrorCode.NOT_FOUND:
        raise exc


def _closer(event: PublishedEvent) -> str:
    """Who closed the work, from the event: "patient" when the patient side acted, else the clinic
    login it names, else "system"."""
    if event.payload.get("side") == "patient":
        return "patient"
    return str(event.payload.get("actor_ref", "")) or "system"


def on_booking_event(event: PublishedEvent) -> None:
    ref = str(event.payload.get("booking_ref", ""))
    try:
        if event.event_type == "booking.requested.v1":
            booking = scheduling.get_booking(ref)
            if booking["status"] == "requested":
                open_item(organization_ref=booking["slot"]["organization_ref"],
                          kind=Kind.CONFIRM_BOOKING, subject_ref=booking["public_id"],
                          due_at=_due(booking["slot"]["organization_ref"]))
        elif event.event_type == "booking.confirmed.v1":
            close_item(kind=Kind.CONFIRM_BOOKING, subject_ref=ref, actor_ref=_closer(event))
        elif event.event_type == "booking.cancelled.v1":
            close_item(kind=Kind.CONFIRM_BOOKING, subject_ref=ref, status=Status.CANCELLED,
                       actor_ref=_closer(event))
            _withdraw_from_partner(ref)
        elif event.event_type == "booking.rescheduled.v1":
            old = str(scheduling.get_booking(ref)["rescheduled_from_ref"])
            if old:                                     # the old time is no longer wanted
                _withdraw_from_partner(old)
    except ZoikoError as exc:
        _gone(exc)


def _withdraw_from_partner(booking_ref: str) -> None:
    """The appointment is off while the clinic's booking system was involved (WF-T27, DEV-589):
    stop what has not gone. What may be there already is cancelled by asking the system (WF-T46,
    DEV-615), or, when it takes no cancellations, by a person."""
    for op in connector.withdraw(subject_ref=booking_ref, operation_type="booking.confirm"):
        if connector.can_cancel(op["connector_key"]):
            connector.request_retraction(
                operation_ref=op["public_id"], operation_type=CANCEL_TYPE)
        else:
            open_item(organization_ref=op["organization_ref"], kind=Kind.TELL_CANCELLED,
                      subject_ref=op["public_id"], due_at=_due(op["organization_ref"]))


def _on_cancel_answer(event_type: str, op: dict[str, Any]) -> None:
    """The system did not take the cancellation (refused, or no answer after trying): a person
    cancels it there. It did, or a person recorded that it did: nothing left to do."""
    if event_type == "connector.operation.confirmed.v1":
        close_item(kind=Kind.TELL_CANCELLED, subject_ref=op["public_id"])
    elif event_type in ("connector.operation.rejected.v1", "connector.operation.dead.v1"):
        open_item(organization_ref=op["organization_ref"], kind=Kind.TELL_CANCELLED,
                  subject_ref=op["public_id"], due_at=_due(op["organization_ref"]))


def on_referral_event(event: PublishedEvent) -> None:
    ref = str(event.payload.get("referral_ref", ""))
    try:
        if event.event_type == "referral.issued.v1":
            found = referral.get_referral(ref)
            if found["state"] == "issued":
                open_item(organization_ref=found["destination_organization_ref"],
                          kind=Kind.DECIDE_REFERRAL, subject_ref=found["public_id"],
                          due_at=_due(found["destination_organization_ref"]))
        elif event.event_type == "referral.decided.v1":
            close_item(kind=Kind.DECIDE_REFERRAL, subject_ref=ref, actor_ref=_closer(event))
    except ZoikoError as exc:
        _gone(exc)


def on_message_event(event: PublishedEvent) -> None:
    if event.event_type != "message.sent.v1":
        return
    ref = str(event.payload.get("thread_ref", ""))
    try:
        if event.payload.get("side") == "patient":
            thread = messaging.get_thread(ref)
            open_item(organization_ref=thread["organization_ref"], kind=Kind.ANSWER_MESSAGE,
                      subject_ref=thread["public_id"],
                      due_at=_due(thread["organization_ref"]))
        else:
            close_item(kind=Kind.ANSWER_MESSAGE, subject_ref=ref, actor_ref=_closer(event))
    except ZoikoError as exc:
        _gone(exc)


def on_rights_event(event: PublishedEvent) -> None:
    """A data request opens work for the clinic, due on the date a country pack gave it (or the
    clinic's own response target when none did), and closes it when the request ends."""
    ref = str(event.payload.get("case_ref", ""))
    try:
        if event.event_type == "rights.requested.v1":
            case = rights.get_case(ref)
            if case["state"] in ("received", "in_progress"):
                due = (dt.datetime.fromisoformat(case["due_at"]) if case["due_at"]
                       else _due(case["organization_ref"]))
                open_item(organization_ref=case["organization_ref"],
                          kind=Kind.ANSWER_DATA_REQUEST, subject_ref=case["public_id"],
                          due_at=due)
        elif event.event_type == "rights.withdrawn.v1":
            close_item(kind=Kind.ANSWER_DATA_REQUEST, subject_ref=ref, status=Status.CANCELLED,
                       actor_ref="patient")
        elif event.event_type == "rights.closed.v1":
            close_item(kind=Kind.ANSWER_DATA_REQUEST, subject_ref=ref, actor_ref=_closer(event))
    except ZoikoError as exc:
        _gone(exc)


def on_partner_event(event: PublishedEvent) -> None:
    """A partner operation that gave up (DEV-226), or was still in flight when a person switched
    its partner off (DEV-607), becomes work for the clinic that asked (GHE-13 T-55), so it is
    tracked and someone can claim it; a final answer, from the partner or settled by a person,
    closes it."""
    ref = str(event.payload.get("operation_ref", ""))
    try:
        found = connector.get_operation(ref)
        if found["operation_type"] == CANCEL_TYPE:
            _on_cancel_answer(event.event_type, found)
            return
        if event.event_type == "connector.operation.dead.v1":
            op = connector.get_operation(ref)
            if op["state"] == "dead":
                open_item(organization_ref=op["organization_ref"],
                          kind=Kind.SETTLE_PARTNER_OPERATION, subject_ref=op["public_id"],
                          due_at=_due(op["organization_ref"]))
        elif event.event_type == "connector.operation.held.v1":
            op = connector.get_operation(ref)
            if op["state"] not in ("confirmed", "rejected"):
                open_item(organization_ref=op["organization_ref"],
                          kind=Kind.SETTLE_PARTNER_OPERATION, subject_ref=op["public_id"],
                          due_at=_due(op["organization_ref"]))
        elif event.event_type in ("connector.operation.confirmed.v1",
                                  "connector.operation.rejected.v1",
                                  "connector.operation.cancelled.v1"):
            close_item(kind=Kind.SETTLE_PARTNER_OPERATION, subject_ref=ref)
            if event.event_type == "connector.operation.rejected.v1":    # it holds nothing
                close_item(kind=Kind.TELL_CANCELLED, subject_ref=ref, status=Status.CANCELLED)
    except ZoikoError as exc:
        _gone(exc)


def on_contact_event(event: PublishedEvent) -> None:
    """GHE-16 TC39 (DEV-449): a patient must be contacted another way; done when someone records
    what they did."""
    ref = str(event.payload.get("fallback_ref", ""))
    if event.event_type == "comms.contact_needed.v1":
        org = str(event.payload.get("organization_ref", ""))
        open_item(organization_ref=org, kind=Kind.CONTACT_PATIENT, subject_ref=ref,
                  due_at=_due(org))
    elif event.event_type == "comms.contact_done.v1":
        close_item(kind=Kind.CONTACT_PATIENT, subject_ref=ref, actor_ref=_closer(event))


def on_emergency_event(event: PublishedEvent) -> None:
    """A doctor opened emergency access: the clinic's administrators are asked to review it within a
    day, and the work closes when someone has (DEV-797). The event names the use, never the
    patient or the reason."""
    ref = str(event.payload.get("access_ref", ""))
    if event.event_type == "emergency.access_opened.v1":
        open_item(organization_ref=str(event.payload.get("organization_ref", "")),
                  kind=Kind.REVIEW_EMERGENCY, subject_ref=ref,
                  due_at=utc_now() + dt.timedelta(hours=EMERGENCY_REVIEW_HOURS))
    elif event.event_type == "emergency.access_reviewed.v1":
        close_item(kind=Kind.REVIEW_EMERGENCY, subject_ref=ref, actor_ref=_closer(event))


def register_subscribers() -> None:
    """Idempotent: safe to call at start-up and again from tests."""
    for consumer, prefix, handler in (
        (BOOKING_CONSUMER, "booking.", on_booking_event),
        (REFERRAL_CONSUMER, "referral.", on_referral_event),
        (MESSAGE_CONSUMER, "message.", on_message_event),
        (RIGHTS_CONSUMER, "rights.", on_rights_event),
        (PARTNER_CONSUMER, "connector.operation.", on_partner_event),
        (CONTACT_CONSUMER, "comms.contact_", on_contact_event),
        (EMERGENCY_CONSUMER, "emergency.", on_emergency_event),
    ):
        if not any(s.consumer == consumer for s in subscriptions()):
            subscribe(consumer, prefix, handler)
