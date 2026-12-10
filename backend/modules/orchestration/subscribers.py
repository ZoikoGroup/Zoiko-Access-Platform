"""Starts the standard journeys when something happens, and moves them on as it carries on.
Runs in the event-delivery worker, in the EVENT's tenant. Events carry only references; everything
else is read here.

Starting (DEV-395, decided 27 Nov 2026): a referral arriving at a clinic, or a person joining a
clinic's waiting list. Nothing starts unless the clinic published that journey (Workflow engine
page, "Standard journeys"). Who is accountable:
  * a referral: the doctor the clinic named to answer referrals (DEV-109), else the administrator
    who published the journey;
  * a waiting-list entry: the administrator who published the journey (they can hand it on).

Moving on (DEV-407, decided 30 Nov 2026: the source module's record is the evidence):
  referral   acknowledged            -> validated   ("seen")
             accepted                -> accepted    (through validated if it was never marked seen)
             declined                -> cancelled
             its booking confirmed   -> in_progress ("booked"): the receiving clinic confirmed a
                                        booking of the referred service for the referred patient
             that booking attended   -> output_available ("seen by the clinic")
  waitlist   a time offered          -> accepted    ("offered", through validated)
             closed because booked   -> in_progress ("booked"), the booking as evidence
             that booking attended   -> output_available ("attended")
             closed: left or died    -> cancelled
Nothing closes a journey by itself: the accountable person closes it. "More information needed"
and a missed appointment move nothing; the deadlines keep running and escalate as before.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import Any

from foundation.dispatch import subscribe, subscriptions
from foundation.errors import ErrorCode, ZoikoError
from foundation.outbox import PublishedEvent
from modules.referral import api as referral
from modules.scheduling import api as scheduling
from modules.waitlist import api as waitlist

from .definitions import TEMPLATES
from .engine import advance_automatically, start_automatically, subjects_moved_on

REFERRALS = "orchestration.referral_journey"
WAITLIST = "orchestration.waitlist_journey"
REFERRAL_STEPS = "orchestration.referral_journey_steps"
WAITLIST_STEPS = "orchestration.waitlist_journey_steps"
ATTENDANCE = "orchestration.waitlist_journey_attendance"
REFERRAL_BOOKINGS = "orchestration.referral_journey_bookings"
REFERRAL_KEY = TEMPLATES["referral"]["key"]
WAITLIST_KEY = TEMPLATES["waitlist"]["key"]


def _when(value: object) -> dt.datetime | None:
    return dt.datetime.fromisoformat(value) if isinstance(value, str) and value else None


def _get(read: Callable[[str], dict[str, Any]], ref: str) -> dict[str, Any] | None:
    try:
        return read(ref)
    except ZoikoError as exc:
        if exc.code == ErrorCode.NOT_FOUND:
            return None
        raise


def on_referral_issued(event: PublishedEvent) -> None:
    ref = str(event.payload.get("referral_ref", ""))
    found = _get(referral.get_referral, ref)
    if found is None or found["state"] != "issued":
        return                                       # gone, or already answered: nothing to track
    org = found["destination_organization_ref"]
    inbox = referral.inbox_dict(org) or {}
    start_automatically(definition_key=REFERRAL_KEY, subject_ref=ref,
                        organization_ref=org, owner_ref=str(inbox.get("owner_ref", "")))


def on_referral_step(event: PublishedEvent) -> None:
    ref = str(event.payload.get("referral_ref", ""))
    found = _get(referral.get_referral, ref)
    if found is None:
        return
    if event.event_type == "referral.acknowledged.v1":
        advance_automatically(definition_key=REFERRAL_KEY, subject_ref=ref, to_state="validated",
                              evidence_ref=ref, at=_when(found.get("acknowledged_at")))
    elif event.event_type == "referral.decided.v1" and found["state"] == "accepted":
        advance_automatically(definition_key=REFERRAL_KEY, subject_ref=ref, to_state="accepted",
                              evidence_ref=ref, at=_when(found.get("decided_at")))
    elif event.event_type == "referral.decided.v1" and found["state"] == "declined":
        advance_automatically(definition_key=REFERRAL_KEY, subject_ref=ref, to_state="cancelled",
                              evidence_ref=ref, at=_when(found.get("decided_at")),
                              note="The receiving clinic declined the referral.")


def on_waitlist_joined(event: PublishedEvent) -> None:
    ref = str(event.payload.get("entry_ref", ""))
    found = _get(waitlist.get_entry, ref)
    if found is None or found["state"] != "waiting":
        return
    start_automatically(definition_key=WAITLIST_KEY, subject_ref=ref,
                        organization_ref=found["organization_ref"], owner_ref="")


def on_waitlist_step(event: PublishedEvent) -> None:
    ref = str(event.payload.get("entry_ref", ""))
    if event.event_type == "waitlist.offered.v1":
        found = _get(waitlist.get_entry, ref)
        if found is not None:
            advance_automatically(definition_key=WAITLIST_KEY, subject_ref=ref,
                                  to_state="accepted", evidence_ref=ref,
                                  at=_when(found.get("offered_at")))
    elif event.event_type == "waitlist.closed.v1":
        reason = event.payload.get("reason")
        if reason == "booked":
            booking = str(event.payload.get("booking_ref") or "")
            advance_automatically(definition_key=WAITLIST_KEY, subject_ref=ref,
                                  to_state="in_progress", evidence_ref=booking or ref)
        elif reason in ("left", "died"):
            advance_automatically(
                definition_key=WAITLIST_KEY, subject_ref=ref, to_state="cancelled",
                evidence_ref=ref, note="The waiting-list entry was closed: "
                + ("the person left the list." if reason == "left" else "a death was recorded."))


def on_attendance(event: PublishedEvent) -> None:
    """The booking that ended a waiting-list entry, or that a referral led to, was attended: that
    journey is "attended" ("seen by the clinic" for a referral)."""
    if event.payload.get("attendance") != "attended":
        return
    booking = str(event.payload.get("booking_ref", ""))
    found = _get(scheduling.get_booking, booking)
    if found is None:
        return
    for key in (WAITLIST_KEY, REFERRAL_KEY):
        for subject in subjects_moved_on(key, booking):
            advance_automatically(definition_key=key, subject_ref=subject,
                                  to_state="output_available", evidence_ref=booking,
                                  at=_when(found.get("attendance_at")))


def on_referral_booking(event: PublishedEvent) -> None:
    """A confirmed booking of a referred service, for the referred patient, after the referral
    was accepted: the referral's journey is "booked", with the booking as evidence (DEV-409)."""
    if event.event_type != "booking.confirmed.v1":
        return
    booking = str(event.payload.get("booking_ref", ""))
    found = _get(scheduling.get_booking, booking)
    if found is None:
        return
    service = found["slot"]["service_ref"]
    for r in referral.list_referrals(person_refs=[found["person_ref"]]):
        if r["service_ref"] == service and r["state"] == "accepted":
            advance_automatically(definition_key=REFERRAL_KEY, subject_ref=r["public_id"],
                                  to_state="in_progress", evidence_ref=booking)


def register_subscribers() -> None:
    """Idempotent: safe to call at start-up and again from tests."""
    current = {s.consumer for s in subscriptions()}
    if REFERRALS not in current:
        subscribe(REFERRALS, "referral.issued.v1", on_referral_issued)
    if WAITLIST not in current:
        subscribe(WAITLIST, "waitlist.joined.v1", on_waitlist_joined)
    # One prefix per consumer: each step handler ignores the event types it does not move on.
    if REFERRAL_STEPS not in current:
        subscribe(REFERRAL_STEPS, "referral.", on_referral_step)
    if WAITLIST_STEPS not in current:
        subscribe(WAITLIST_STEPS, "waitlist.", on_waitlist_step)
    if ATTENDANCE not in current:
        subscribe(ATTENDANCE, "booking.attendance.v1", on_attendance)
    if REFERRAL_BOOKINGS not in current:
        subscribe(REFERRAL_BOOKINGS, "booking.confirmed.v1", on_referral_booking)
    from . import partners  # partner updates (DEV-499)

    partners.register()
