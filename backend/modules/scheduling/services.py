"""Creating slots, booking, confirming and cancelling.

Access: booking, confirming and cancelling need a policy RECEIPT, an ALLOW decision for exactly
this actor, operation, organization and patient (see policy.check_receipt). Callers get one
from policy.authorize(), which records denials. The domain therefore enforces access itself.

Every change is audited and emits an outbox event in the same transaction.
"""
from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Q, QuerySet
from django.db.models.functions import TruncDate

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.event_catalog import EVENTS
from foundation.outbox import emit
from foundation.stats import summarize
from foundation.timeutil import Clock, TimeError, from_local, get_zone, utc_now
from modules.catalog import api as catalog
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy
from modules.trust import api as trust

from .history import PATIENT_SIDE_ROLES, log_event, side_of
from .models import (
    ACTIVE_BOOKING,
    CLINIC_CANCEL_REASONS,
    PATIENT_CANCEL_REASONS,
    Attendance,
    Booking,
    BookingEventSource,
    BookingStatus,
    Slot,
    SlotStatus,
)

WRITE_BOOKING = "write:booking"
MAX_REPEAT_DAYS = 31          # one request fills at most a month of days
MAX_NEW_SLOTS = 400           # and at most this many times in all
# Only organization staff may confirm. (Patients and guardians may book and cancel.)
CONFIRMING_ROLES = frozenset({"R04", "R13"})


def _audit(by: str, action: str, object_type: str, object_ref: str) -> None:
    record(actor_ref=by, action=action, object_type=object_type, object_ref=object_ref,
           outcome=AuditOutcome.ALLOWED)


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _event(
    event_type: str, booking: Booking, *, actor_ref: str = "", side: str = ""
) -> None:
    """Which booking changed, and who acted: the side (patient or clinic) and, for clinic staff
    only, their login. A patient is never named: only "patient"."""
    payload = {
        "booking_ref": booking.public_id, "slot_ref": booking.slot.public_id,
        "service_ref": booking.slot.service_ref, "status": booking.status,
    }
    if side:
        payload["side"] = side
    if actor_ref and side != "patient":
        payload["actor_ref"] = actor_ref
    emit(event_type=event_type, aggregate_type="booking", aggregate_ref=booking.public_id,
         payload=payload)


def _times_opened(service_ref: str) -> None:
    """Say that a time of this service may now be free (new times, or a booking was freed). The
    waiting list listens; the event holds only the service id."""
    emit(event_type="slot.opened.v1", aggregate_type="service", aggregate_ref=service_ref,
         payload={"service_ref": service_ref})


# ------------------------------------------------------------------ slots
def create_slots(
    *,
    service_ref: str,
    location_ref: str,
    first_local: dt.datetime,
    count: int,
    actor_public_id: str,
    decision: policy.Decision,
    step_minutes: int | None = None,
    provider_ref: str = "",
    days: int = 1,
    weekdays_only: bool = False,
    operation: str = "write:catalog",
    clock: Clock | None = None,
) -> list[dict[str, Any]]:
    """Add `count` back-to-back slots starting at a wall-clock time at the location, and the same
    for each of the next days (`days` in all; with `weekdays_only` Saturdays and Sundays are
    skipped and do not use up a day).

    `first_local` is NAIVE: the number on the clinic's clock. Times that do not exist (the
    spring-forward gap) or happen twice (fall-back) are refused rather than guessed (DEV-017).
    All slots are created or none, whatever the number of days.
    """
    service = catalog.get_service(service_ref)
    policy.check_receipt(
        decision, actor_public_id=actor_public_id, operation=operation,
        organization_public_id=service["organization_ref"], subject_ref=None,
    )
    if not 1 <= count <= 200:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["count"])
    if not 1 <= days <= MAX_REPEAT_DAYS or count * days > MAX_NEW_SLOTS:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["days"])
    location = catalog.get_location(location_ref)
    if service["status"] != "active" or location["status"] != "active":
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["service"])
    if service["organization_ref"] != location["organization_ref"]:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["location"])
    if provider_ref and not trust.is_clinician_at(provider_ref, service["organization_ref"]):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["provider"])   # must be a doctor here
    step = step_minutes or int(service["duration_minutes"])
    if not 5 <= step <= 480:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["step_minutes"])
    duration = dt.timedelta(minutes=int(service["duration_minutes"]))
    now = utc_now(clock)
    created: list[Slot] = []
    # The days to fill: `days` of them, counting from the first, leaving out weekends if asked.
    day_starts: list[dt.datetime] = []
    cursor = first_local
    while len(day_starts) < days:
        if not (weekdays_only and cursor.weekday() >= 5):
            day_starts.append(cursor)
        cursor += dt.timedelta(days=1)
    with transaction.atomic():
        for day_start in day_starts:
            for i in range(count):
                try:
                    start = from_local(
                        day_start + dt.timedelta(minutes=i * step), location["time_zone"]
                    ).instant
                except TimeError:
                    raise ZoikoError(
                        ErrorCode.VALIDATION_FAILED, fields=["first_local"]) from None
                if start <= now:
                    raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["first_local"])
                earlier = Slot.objects.filter(
                    service_ref=service_ref, location_ref=location_ref, starts_at=start,
                    provider_ref=provider_ref, status=SlotStatus.WITHDRAWN, **_scope()).first()
                if earlier is not None:                 # taken off the calendar before: put it back
                    earlier.status, earlier.ends_at = SlotStatus.OPEN, start + duration
                    earlier.entity_version += 1
                    earlier.save(update_fields=[
                        "status", "ends_at", "entity_version", "updated_at"])
                    created.append(earlier)
                    continue
                try:
                    with transaction.atomic():
                        created.append(Slot.objects.create(
                            service_ref=service_ref, location_ref=location_ref,
                            organization_ref=service["organization_ref"], starts_at=start,
                            ends_at=start + duration, local_zone=location["time_zone"],
                            provider_ref=provider_ref,
                        ))
                except IntegrityError:
                    raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None
        _audit(actor_public_id, "slot.create", "service", service_ref)
        _times_opened(service_ref)
        return [slot_dict(s) for s in created]


MAX_WITHDRAW_SPAN_DAYS = 62


def withdraw_slot(
    *,
    slot_ref: str,
    actor_public_id: str,
    decision: policy.Decision,
    operation: str = "write:catalog",
    clock: Clock | None = None,
) -> None:
    """Take ONE free, future time off the calendar. A time that has a booking (waiting or
    confirmed), is already withdrawn, or has already started is refused and nothing changes.
    The time can be put back by creating it again."""
    slot = Slot.objects.select_for_update().filter(public_id=slot_ref, **_scope()).first()
    if slot is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    policy.check_receipt(
        decision, actor_public_id=actor_public_id, operation=operation,
        organization_public_id=slot.organization_ref, subject_ref=None,
    )
    taken = Booking.objects.filter(slot=slot, status__in=ACTIVE_BOOKING).exists()
    if slot.status != SlotStatus.OPEN or slot.starts_at <= utc_now(clock) or taken:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    slot.status = SlotStatus.WITHDRAWN
    slot.entity_version += 1
    slot.save(update_fields=["status", "entity_version", "updated_at"])
    _audit(actor_public_id, "slot.withdraw_one", "slot", slot_ref)


def withdraw_slots(
    *,
    service_ref: str,
    first_day: dt.date,
    last_day: dt.date,
    actor_public_id: str,
    decision: policy.Decision,
    provider_ref: str = "",
    dry_run: bool = False,
    clock: Clock | None = None,
) -> int:
    """Take the FREE, FUTURE times of a service off the calendar for these clinic days (both ends
    included, by each time's own clinic clock), for one doctor if given. A time that has a booking,
    waiting or confirmed, is NEVER touched: those appointments are cancelled or moved one by one.
    With `dry_run` it only counts. Returns how many times were (or would be) taken off.

    A withdrawn time can be put back by creating the same time again."""
    service = catalog.get_service(service_ref)
    policy.check_receipt(
        decision, actor_public_id=actor_public_id, operation="write:catalog",
        organization_public_id=service["organization_ref"], subject_ref=None,
    )
    if last_day < first_day or (last_day - first_day).days >= MAX_WITHDRAW_SPAN_DAYS:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["last_day"])
    now = utc_now(clock)
    taken = Booking.objects.filter(slot=OuterRef("pk"), status__in=ACTIVE_BOOKING)
    rows = (
        Slot.objects.filter(
            service_ref=service_ref, status=SlotStatus.OPEN, starts_at__gt=now,
            # a day either side of the range, then the exact clinic day is checked per time
            starts_at__gte=dt.datetime.combine(first_day, dt.time.min, dt.timezone.utc)
            - dt.timedelta(days=1),
            starts_at__lt=dt.datetime.combine(last_day, dt.time.min, dt.timezone.utc)
            + dt.timedelta(days=2),
            **_scope())
        .annotate(is_taken=Exists(taken)).filter(is_taken=False)
    )
    if provider_ref:
        rows = rows.filter(provider_ref=provider_ref)
    chosen = [s for s in rows if first_day <= s.starts_at.astimezone(get_zone(s.local_zone)).date()
              <= last_day]
    if dry_run or not chosen:
        return len(chosen)
    with transaction.atomic():
        Slot.objects.filter(pk__in=[s.pk for s in chosen]).update(
            status=SlotStatus.WITHDRAWN, updated_at=now)
        _audit(actor_public_id, "slot.withdraw", "service", service_ref)
    return len(chosen)


def _open_slots(service_ref: str, now: dt.datetime) -> QuerySet[Slot]:
    taken = Booking.objects.filter(slot=OuterRef("pk"), status__in=ACTIVE_BOOKING)
    return (
        Slot.objects.filter(
            service_ref=service_ref, status=SlotStatus.OPEN, starts_at__gt=now, **_scope())
        .annotate(is_taken=Exists(taken))
        .filter(is_taken=False)
    )


def open_slots_of_provider(provider_ref: str, *, limit: int = 200,
                           clock: Clock | None = None) -> list[dict[str, Any]]:
    """The free future times that belong to one doctor, soonest first (DEV-736). A time with a
    waiting or confirmed booking is not free and is left out; the doctor sees it as a visit."""
    taken = Booking.objects.filter(slot=OuterRef("pk"), status__in=ACTIVE_BOOKING)
    rows = (Slot.objects.filter(provider_ref=provider_ref, status=SlotStatus.OPEN,
                                starts_at__gt=utc_now(clock), **_scope())
            .annotate(is_taken=Exists(taken)).filter(is_taken=False))
    return [slot_dict(s) for s in rows.order_by("starts_at")[: max(1, min(limit, 500))]]


def open_slot_places(clock: Clock | None = None) -> dict[str, set[str]]:
    """For every service, the sites where it has at least one free future time:
    {service public id: {location public id, ...}}. Used to find a service's nearest site."""
    taken = Booking.objects.filter(slot=OuterRef("pk"), status__in=ACTIVE_BOOKING)
    rows = (
        Slot.objects.filter(status=SlotStatus.OPEN, starts_at__gt=utc_now(clock), **_scope())
        .annotate(is_taken=Exists(taken))
        .filter(is_taken=False)
        .values_list("service_ref", "location_ref")
        .distinct()
    )
    places: dict[str, set[str]] = {}
    for service_ref, location_ref in rows:
        places.setdefault(service_ref, set()).add(location_ref)
    return places


def open_slots_with_doctor(
    *, limit: int = 1000, clock: Clock | None = None
) -> list[dict[str, Any]]:
    """Every free future time that has a named doctor, soonest first, across all services (for the
    provider directory). Times without a doctor are not listed: they name nobody to find."""
    taken = Booking.objects.filter(slot=OuterRef("pk"), status__in=ACTIVE_BOOKING)
    rows = (
        Slot.objects.filter(status=SlotStatus.OPEN, starts_at__gt=utc_now(clock), **_scope())
        .exclude(provider_ref="")
        .annotate(is_taken=Exists(taken))
        .filter(is_taken=False)
        .order_by("starts_at")
    )
    return [slot_dict(s) for s in rows[: max(1, min(limit, 5000))]]


def upcoming_with_doctor(
    organization_ref: str, *, clock: Clock | None = None, limit: int = 200,
) -> list[dict[str, Any]]:
    """Future appointments at this clinic that are booked with a named doctor: doctor and time only,
    for finding the ones whose doctor has left (DEV-588)."""
    rows = Booking.objects.select_related("slot").filter(
        status__in=ACTIVE_BOOKING, slot__organization_ref=organization_ref,
        slot__starts_at__gt=utc_now(clock), **_scope(),
    ).exclude(slot__provider_ref="").order_by("slot__starts_at")[:limit]
    return [{"provider_ref": b.slot.provider_ref, "local_zone": b.slot.local_zone,
             "local_start": b.slot.starts_at.astimezone(ZoneInfo(b.slot.local_zone)).isoformat()}
            for b in rows]


def list_open_slots(
    service_ref: str, *, until: dt.datetime | None = None, limit: int = 60,
    clock: Clock | None = None,
) -> list[dict[str, Any]]:
    rows = _open_slots(service_ref, utc_now(clock))
    if until is not None:
        rows = rows.filter(starts_at__lt=until)
    return [slot_dict(s) for s in rows.order_by("starts_at")[: max(1, min(limit, 200))]]


def slot_dict(slot: Slot) -> dict[str, Any]:
    local = slot.starts_at.astimezone(get_zone(slot.local_zone))
    return {
        "public_id": slot.public_id, "service_ref": slot.service_ref,
        "location_ref": slot.location_ref, "organization_ref": slot.organization_ref,
        "starts_at": slot.starts_at.isoformat(), "ends_at": slot.ends_at.isoformat(),
        "local_zone": slot.local_zone, "local_start": local.replace(tzinfo=None).isoformat(),
        "status": slot.status, "provider_ref": slot.provider_ref,
    }


# ------------------------------------------------------------------ bookings
def booking_dict(booking: Booking) -> dict[str, Any]:
    return {
        "public_id": booking.public_id, "status": booking.status,
        "person_ref": booking.person_ref, "booked_by_ref": booking.booked_by_ref,
        "created_at": booking.created_at.isoformat(), "slot": slot_dict(booking.slot),
        "rescheduled_from_ref": booking.rescheduled_from_ref,
        "follow_up_note_ref": booking.follow_up_note_ref,
        "attendance": booking.attendance,
        "cancel_reason": booking.cancel_reason,
        "pending_change": booking.pending_change,
        "attendance_at": booking.attendance_at.isoformat() if booking.attendance_at else None,
        "running_late_minutes": booking.running_late_minutes,
        "running_late_at": (booking.running_late_at.isoformat()
                            if booking.running_late_at else None),
        "checked_in_at": booking.checked_in_at.isoformat() if booking.checked_in_at else None,
        "clinic_delay_minutes": booking.clinic_delay_minutes,
        "clinic_delay_at": (booking.clinic_delay_at.isoformat()
                            if booking.clinic_delay_at else None),
    }


def _own_booking(booking_ref: str) -> Booking:
    row = Booking.objects.select_related("slot").filter(
        public_id=booking_ref, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row


def book(
    *,
    slot_ref: str,
    person_ref: str,
    actor_public_id: str,
    decision: policy.Decision,
    clock: Clock | None = None,
    follow_up_note_ref: str = "",
) -> dict[str, Any]:
    """Request a booking on an open slot for a patient. Needs a policy receipt.
    `follow_up_note_ref`: the note whose follow-up this is, already checked by the caller."""
    with transaction.atomic():
        # Lock the slot row so two people booking it at once are taken one after the other.
        slot = Slot.objects.select_for_update().filter(public_id=slot_ref, **_scope()).first()
        if slot is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_BOOKING,
            organization_public_id=slot.organization_ref, subject_ref=person_ref,
        )
        if slot.status != SlotStatus.OPEN or slot.starts_at <= utc_now(clock):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["slot"])
        if not catalog.is_offered(catalog.get_service(slot.service_ref)):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["slot"])   # not published yet
        try:
            with transaction.atomic():
                booking = Booking.objects.create(
                    slot=slot, person_ref=person_ref, booked_by_ref=actor_public_id,
                    follow_up_note_ref=follow_up_note_ref)
        except IntegrityError:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None  # someone else got it
        trust.link_person_to_site(person_ref, slot.organization_ref, "booking")
        _audit(actor_public_id, "booking.request", "booking", booking.public_id)
        _event("booking.requested.v1", booking, actor_ref=actor_public_id,
               side=side_of(decision.role_code))
        log_event(booking, "requested", state_from="", state_to=booking.status,
                  source=side_of(decision.role_code), actor_ref=actor_public_id, clock=clock)
        return booking_dict(booking)


def confirm(
    *, booking_ref: str, actor_public_id: str, decision: policy.Decision
) -> dict[str, Any]:
    """The organization accepts a requested booking. A clinic that has chosen a booking system
    (a partner connector) does not confirm by hand: its system must answer (modules/bookingflow,
    confirm_from_provider below), so this refuses with PARTNER_UNCONFIRMED, unless that system is
    down, when confirming by hand is the alternate path (DEV-221)."""
    with transaction.atomic():
        booking = _own_booking(booking_ref)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_BOOKING,
            organization_public_id=booking.slot.organization_ref, subject_ref=booking.person_ref,
        )
        if decision.role_code not in CONFIRMING_ROLES:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        if booking.status == BookingStatus.CONFIRMED:
            return booking_dict(booking)                    # repeating is harmless
        if trust.booking_system_of(booking.slot.organization_ref):
            from modules.bookingflow import api as bookingflow

            # The clinic's system decides, unless it is down (circuit open or halted, DEV-221) or
            # its market no longer allows it (DEV-229): then staff may confirm by hand, the
            # alternate path (GHE-20 C-08).
            if bookingflow.partner_decides(booking.slot.organization_ref):
                raise ZoikoError(ErrorCode.PARTNER_UNCONFIRMED)
        if booking.status != BookingStatus.REQUESTED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        booking.status = BookingStatus.CONFIRMED
        booking.confirmed_at = utc_now()
        booking.entity_version += 1
        booking.save(update_fields=["status", "confirmed_at", "entity_version", "updated_at"])
        _audit(actor_public_id, "booking.confirm", "booking", booking.public_id)
        _link_doctor(booking, actor_public_id)
        _event("booking.confirmed.v1", booking, actor_ref=actor_public_id,
               side=side_of(decision.role_code))
        log_event(booking, "confirmed", state_from=BookingStatus.REQUESTED,
                  state_to=booking.status, source=side_of(decision.role_code),
                  actor_ref=actor_public_id)
        _finish_move(booking, actor_public_id, side_of(decision.role_code))
        return booking_dict(booking)


def assign_doctor(
    *, booking_ref: str, provider_ref: str, actor_public_id: str, decision: policy.Decision,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Reception chooses or changes the doctor of a booking that has not started (DEV-803). The
    doctor must hold a care role at the clinic, and may not already be booked at that time (the
    database refuses it: 409). A confirmed booking gives the new doctor the care link a confirmed
    appointment gives; the earlier doctor's link runs out as it would have."""
    with transaction.atomic():
        booking = _own_booking(booking_ref)
        slot = Slot.objects.select_for_update().get(pk=booking.slot_id)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_BOOKING,
            organization_public_id=slot.organization_ref, subject_ref=booking.person_ref,
        )
        if decision.role_code not in CONFIRMING_ROLES:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        if booking.status not in (BookingStatus.REQUESTED, BookingStatus.CONFIRMED) \
                or slot.starts_at <= utc_now(clock):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)       # cancelled, or already started
        if not provider_ref or not trust.is_clinician_at(provider_ref, slot.organization_ref):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["doctor"])
        if slot.provider_ref == provider_ref:
            return booking_dict(booking)                        # repeating is harmless
        slot.provider_ref = provider_ref
        try:
            with transaction.atomic():
                slot.save(update_fields=["provider_ref"])
        except IntegrityError:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None   # busy at that time
        booking.slot = slot
        booking.entity_version += 1
        booking.save(update_fields=["entity_version", "updated_at"])
        _audit(actor_public_id, "booking.doctor_assigned", "booking", booking.public_id)
        if booking.status == BookingStatus.CONFIRMED:
            _link_doctor(booking, actor_public_id)
        log_event(booking, "doctor_assigned", state_from=booking.status,
                  state_to=booking.status, source=side_of(decision.role_code),
                  actor_ref=actor_public_id, related_ref=provider_ref)
        return booking_dict(booking)


def decline_from_provider(
    *, booking_ref: str, operation_ref: str, clock: Clock | None = None
) -> dict[str, Any]:
    """The clinic's booking system refused a requested booking: it is cancelled and the time is
    free again. Only a REQUESTED booking can be refused; repeating changes nothing."""
    with transaction.atomic():
        booking = _own_booking(booking_ref)
        if booking.status == BookingStatus.CANCELLED:
            return booking_dict(booking)
        if booking.status != BookingStatus.REQUESTED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        booking.status = BookingStatus.CANCELLED
        booking.pending_change = ""
        booking.cancelled_by_ref = "system"
        booking.entity_version += 1
        booking.save(update_fields=["status", "cancelled_by_ref", "pending_change",
                                    "entity_version", "updated_at"])
        _audit("system", "booking.decline_from_provider", "booking", booking.public_id)
        _event("booking.cancelled.v1", booking, actor_ref="system", side="system")
        log_event(booking, "cancelled", state_from=BookingStatus.REQUESTED,
                  state_to=booking.status, source="system", actor_ref="system",
                  reason_code="provider_refused", related_ref=operation_ref[:22], clock=clock)
        _restore_origin(booking, "system", "system")
        if booking.slot.starts_at > utc_now(clock):
            _times_opened(booking.slot.service_ref)
        return booking_dict(booking)


CARE_LINK_AFTER_VISIT = dt.timedelta(days=30)


def confirm_from_provider(
    *, booking_ref: str, operation_ref: str, clock: Clock | None = None
) -> dict[str, Any]:
    """The clinic's booking system (a partner) has itself confirmed a requested booking.

    This is the provider's word, not a person's: it carries no login, the history says "system"
    with the connector operation as the related reference, and it only ever runs from a
    confirmation the connector has marked as the partner's own (the caller checks that; see
    modules/bookingflow). Repeating it changes nothing."""
    with transaction.atomic():
        booking = _own_booking(booking_ref)
        if booking.status == BookingStatus.CONFIRMED:
            return booking_dict(booking)
        if booking.status != BookingStatus.REQUESTED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        booking.status = BookingStatus.CONFIRMED
        booking.confirmed_at = utc_now(clock)
        booking.entity_version += 1
        booking.save(update_fields=["status", "confirmed_at", "entity_version", "updated_at"])
        _audit("system", "booking.confirm_from_provider", "booking", booking.public_id)
        _link_doctor(booking, "system")
        _event("booking.confirmed.v1", booking, actor_ref="system", side="system")
        log_event(booking, "confirmed", state_from=BookingStatus.REQUESTED,
                  state_to=booking.status, source="system", actor_ref="system",
                  related_ref=operation_ref[:22], clock=clock)
        _finish_move(booking, "system", "system")
        return booking_dict(booking)


def _link_doctor(booking: Booking, confirmed_by: str) -> None:
    """A confirmed appointment gives the doctor a care relationship with the patient (the link
    the access rules require before a doctor may see them). It is tied to the clinic site
    (it counts only while the doctor holds a care role there) and runs until 30 days after the
    visit (30 is our own number, DEV-106). If the doctor can no longer hold one, the booking is
    still confirmed."""
    slot = booking.slot
    if not slot.provider_ref:
        return
    try:
        with transaction.atomic():
            trust.ensure_care_relationship(
                actor_public_id=slot.provider_ref, person_public_id=booking.person_ref,
                basis=trust.CareBasis.APPOINTMENT,
                valid_until=slot.ends_at + CARE_LINK_AFTER_VISIT,
                organization_ref=slot.organization_ref, by=confirmed_by)
    except ZoikoError:
        return


def _check_reason(reason: str, role_code: str) -> str:
    """A cancellation reason is optional. If given it must be one of the codes for the side the
    person is on (patient or guardian, or clinic staff)."""
    reason = (reason or "").strip()
    allowed = (PATIENT_CANCEL_REASONS if role_code in PATIENT_SIDE_ROLES else CLINIC_CANCEL_REASONS)
    if reason and reason not in allowed:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["reason"])
    return reason


def _origin_waiting(booking: Booking) -> Booking | None:
    """The confirmed appointment this new request is meant to replace, if it still waits."""
    if not booking.rescheduled_from_ref:
        return None
    origin = Booking.objects.select_related("slot").filter(
        public_id=booking.rescheduled_from_ref, **_scope()).first()
    if origin and origin.status == BookingStatus.CONFIRMED and origin.pending_change == "rebook":
        return origin
    return None


def _restore_origin(booking: Booking, actor_ref: str, side: str) -> None:
    """A requested move was cancelled or turned down: the original appointment is untouched and
    simply stops waiting (T-27)."""
    origin = _origin_waiting(booking)
    if origin is None:
        return
    origin.pending_change = ""
    origin.entity_version += 1
    origin.save(update_fields=["pending_change", "entity_version", "updated_at"])
    log_event(origin, "change_withdrawn", state_from=origin.status, state_to=origin.status,
              source=side, actor_ref=actor_ref, related_ref=booking.public_id)


def _finish_move(booking: Booking, actor_ref: str, side: str) -> None:
    """The clinic confirmed the new time: only now is the original appointment let go (WF-13)."""
    origin = _origin_waiting(booking)
    if origin is None:
        return
    origin.status = BookingStatus.CANCELLED
    origin.pending_change = ""
    origin.cancelled_by_ref = actor_ref
    origin.entity_version += 1
    origin.save(update_fields=["status", "pending_change", "cancelled_by_ref",
                               "entity_version", "updated_at"])
    log_event(origin, "moved_away", state_from=BookingStatus.CONFIRMED, state_to=origin.status,
              source=side, actor_ref=actor_ref, related_ref=booking.public_id)
    log_event(booking, "moved_here", state_from=BookingStatus.CONFIRMED,
              state_to=booking.status, source=side, actor_ref=actor_ref,
              related_ref=origin.public_id)
    if origin.slot.starts_at > utc_now():
        _times_opened(origin.slot.service_ref)                 # the old time is free again


def keep(*, booking_ref: str, actor_public_id: str, decision: policy.Decision) -> dict[str, Any]:
    """The patient takes back their request to cancel a confirmed appointment, before the clinic
    has answered: the appointment simply stays (DEV-108, confirmed 26 Nov 2026, DEV-390). Only the
    patient's side may do it, and only while that request is still waiting."""
    with transaction.atomic():
        booking = _own_booking(booking_ref)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_BOOKING,
            organization_public_id=booking.slot.organization_ref, subject_ref=booking.person_ref,
        )
        if booking.status != BookingStatus.CONFIRMED or booking.pending_change != "cancel":
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)       # nothing waiting to take back
        if decision.role_code not in PATIENT_SIDE_ROLES:
            raise ZoikoError(ErrorCode.POLICY_DENIED)          # the clinic answers instead
        booking.pending_change, booking.cancel_reason = "", ""
        booking.entity_version += 1
        booking.save(update_fields=["pending_change", "cancel_reason", "entity_version",
                                    "updated_at"])
        _audit(actor_public_id, "booking.cancel_request_withdrawn", "booking", booking.public_id)
        log_event(booking, "change_withdrawn", state_from=booking.status,
                  state_to=booking.status, source=side_of(decision.role_code),
                  actor_ref=actor_public_id)
        return booking_dict(booking)


def cancel(
    *, booking_ref: str, actor_public_id: str, decision: policy.Decision, reason: str = ""
) -> dict[str, Any]:
    """Cancel a booking, with an optional reason. The slot becomes bookable again. Cancelling a
    booking that is already cancelled changes nothing (the first reason is kept)."""
    with transaction.atomic():
        booking = _own_booking(booking_ref)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_BOOKING,
            organization_public_id=booking.slot.organization_ref, subject_ref=booking.person_ref,
        )
        if booking.status == BookingStatus.CANCELLED:
            return booking_dict(booking)
        if booking.attendance:
            # DEV-215: once the clinic has recorded whether the patient came, the visit happened
            # (or was missed) on record; cancelling it now would rewrite that history.
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        clean_reason = _check_reason(reason, decision.role_code)
        if (decision.role_code in PATIENT_SIDE_ROLES and booking.status == BookingStatus.CONFIRMED
                and booking.slot.starts_at > utc_now()):
            # The patient asks; the appointment stays until the clinic answers (T-26).
            if booking.pending_change == "cancel":
                return booking_dict(booking)                # asked already
            if booking.pending_change:
                raise ZoikoError(ErrorCode.CONFLICT_VERSION)    # a move is waiting for the clinic
            booking.pending_change = "cancel"
            booking.cancel_reason = clean_reason
            booking.entity_version += 1
            booking.save(update_fields=["pending_change", "cancel_reason", "entity_version",
                                        "updated_at"])
            _audit(actor_public_id, "booking.cancel_request", "booking", booking.public_id)
            log_event(booking, "cancel_requested", state_from=booking.status,
                      state_to=booking.status, source=side_of(decision.role_code),
                      actor_ref=actor_public_id, reason_code=clean_reason)
            return booking_dict(booking)
        # The clinic answers (or cancels by itself), or there is nothing confirmed to protect.
        booking.cancel_reason = clean_reason or (
            booking.cancel_reason if booking.pending_change == "cancel" else "")
        was = booking.status
        booking.status = BookingStatus.CANCELLED
        booking.pending_change = ""
        booking.cancelled_by_ref = actor_public_id
        booking.entity_version += 1
        booking.save(update_fields=["status", "cancelled_by_ref", "cancel_reason",
                                    "pending_change", "entity_version", "updated_at"])
        _audit(actor_public_id, "booking.cancel", "booking", booking.public_id)
        _event("booking.cancelled.v1", booking, actor_ref=actor_public_id,
               side=side_of(decision.role_code))
        log_event(booking, "cancelled", state_from=was, state_to=booking.status,
                  source=side_of(decision.role_code), actor_ref=actor_public_id,
                  reason_code=booking.cancel_reason)
        if was == BookingStatus.REQUESTED:
            _restore_origin(booking, actor_public_id, side_of(decision.role_code))
        if booking.slot.starts_at > utc_now():
            _times_opened(booking.slot.service_ref)             # the time is free again
        return booking_dict(booking)


def _ask_to_move(
    old: Booking, slot: Slot, actor_ref: str, decision: policy.Decision, clock: Clock | None
) -> dict[str, Any]:
    """The patient asks for a new time. The original stays confirmed until the clinic answers."""
    side = side_of(decision.role_code)
    try:
        with transaction.atomic():
            new = Booking.objects.create(
                slot=slot, person_ref=old.person_ref, booked_by_ref=actor_ref,
                rescheduled_from_ref=old.public_id, status=BookingStatus.REQUESTED,
                follow_up_note_ref=old.follow_up_note_ref)
    except IntegrityError:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None      # someone took that time
    old.pending_change = "rebook"
    old.entity_version += 1
    old.save(update_fields=["pending_change", "entity_version", "updated_at"])
    _audit(actor_ref, "booking.reschedule_request", "booking", new.public_id)
    _event("booking.rescheduled.v1", new, actor_ref=actor_ref, side=side)
    log_event(old, "change_requested", state_from=old.status, state_to=old.status, source=side,
              actor_ref=actor_ref, related_ref=new.public_id, clock=clock)
    log_event(new, "requested", state_from="", state_to=new.status, source=side,
              actor_ref=actor_ref, related_ref=old.public_id, clock=clock)
    return booking_dict(new)


def reschedule(
    *,
    booking_ref: str,
    new_slot_ref: str,
    actor_public_id: str,
    decision: policy.Decision,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Move an appointment to another free time of the SAME service at the SAME organization.

    A patient moving a CONFIRMED appointment only asks: the original stays confirmed, and keeps
    its time, until the clinic confirms the new one (then it is let go); if the clinic turns the
    new time down, or the patient withdraws it, nothing changed (GHE-14 WF-13, T-27). Otherwise
    (a waiting request, or the clinic's own move) the old booking is cancelled and a new one
    made in one step; if the new time was just taken, nothing changes. A move made by clinic
    staff of a confirmed appointment stays confirmed."""
    now = utc_now(clock)
    with transaction.atomic():
        old = _own_booking(booking_ref)
        slot = Slot.objects.select_for_update().filter(
            public_id=new_slot_ref, **_scope()).first()
        if slot is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_BOOKING,
            organization_public_id=old.slot.organization_ref, subject_ref=old.person_ref)
        if old.status not in ACTIVE_BOOKING or old.slot.starts_at <= now:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)       # cancelled, or already happened
        if (slot.pk == old.slot_id or slot.service_ref != old.slot.service_ref
                or slot.organization_ref != old.slot.organization_ref
                or slot.status != SlotStatus.OPEN or slot.starts_at <= now):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["slot"])
        if decision.role_code in PATIENT_SIDE_ROLES and old.pending_change:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)       # a change already waits
        if decision.role_code in PATIENT_SIDE_ROLES and old.status == BookingStatus.CONFIRMED:
            return _ask_to_move(old, slot, actor_public_id, decision, clock)
        keep_confirmed = (old.status == BookingStatus.CONFIRMED
                          and decision.role_code in CONFIRMING_ROLES)
        # A new request that replaces an earlier request keeps pointing at the original
        # appointment that is still waiting to be replaced.
        origin = _origin_waiting(old) if old.status == BookingStatus.REQUESTED else None
        was = old.status
        old.status = BookingStatus.CANCELLED
        old.pending_change = ""
        old.cancelled_by_ref = actor_public_id
        old.entity_version += 1
        old.save(update_fields=["status", "pending_change", "cancelled_by_ref",
                                "entity_version", "updated_at"])
        try:
            with transaction.atomic():
                new = Booking.objects.create(
                    slot=slot, person_ref=old.person_ref, booked_by_ref=actor_public_id,
                    rescheduled_from_ref=origin.public_id if origin else old.public_id,
                    status=BookingStatus.CONFIRMED if keep_confirmed else BookingStatus.REQUESTED,
                    follow_up_note_ref=old.follow_up_note_ref)
        except IntegrityError:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None  # someone took it: undo all
        _audit(actor_public_id, "booking.reschedule", "booking", new.public_id)
        if new.status == BookingStatus.CONFIRMED:
            _link_doctor(new, actor_public_id)
        _event("booking.rescheduled.v1", new, actor_ref=actor_public_id,
               side=side_of(decision.role_code))
        side = side_of(decision.role_code)
        log_event(old, "moved_away", state_from=was, state_to=old.status, source=side,
                  actor_ref=actor_public_id, related_ref=new.public_id, clock=clock)
        log_event(new, "moved_here", state_from="", state_to=new.status, source=side,
                  actor_ref=actor_public_id, related_ref=old.public_id, clock=clock)
        _times_opened(old.slot.service_ref)                    # the old time is free again
        return booking_dict(new)


def mark_attendance(
    *,
    booking_ref: str,
    outcome: str,
    actor_public_id: str,
    decision: policy.Decision,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """The clinic records whether the patient came to a CONFIRMED appointment that has started.

    Only clinic operations staff may do it. It can be corrected later (the audit chain keeps the
    first answer). Saying the same thing twice changes nothing."""
    now = utc_now(clock)
    with transaction.atomic():
        booking = _own_booking(booking_ref)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_BOOKING,
            organization_public_id=booking.slot.organization_ref, subject_ref=booking.person_ref)
        if decision.role_code not in CONFIRMING_ROLES:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        if outcome not in Attendance.values:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["outcome"])
        if booking.status != BookingStatus.CONFIRMED or booking.slot.starts_at > now:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)   # not confirmed, or not started yet
        if booking.attendance == outcome:
            return booking_dict(booking)                   # repeating is harmless
        booking.attendance = outcome
        booking.attendance_by_ref = actor_public_id
        booking.attendance_at = now
        booking.entity_version += 1
        booking.save(update_fields=["attendance", "attendance_by_ref", "attendance_at",
                                    "entity_version", "updated_at"])
        _audit(actor_public_id, f"booking.{outcome}", "booking", booking.public_id)
        log_event(booking, outcome, state_from=booking.status, state_to=booking.status,
                  source=side_of(decision.role_code), actor_ref=actor_public_id, clock=clock)
        emit(event_type="booking.attendance.v1", aggregate_type="booking",
             aggregate_ref=booking.public_id,
             payload={"booking_ref": booking.public_id, "status": booking.status,
                      "attendance": booking.attendance})
        return booking_dict(booking)


# "I'm running late" (DEV-895): the choices a patient has, in minutes; 0 takes it back.
RUNNING_LATE_CHOICES = (0, 10, 20, 30, 45, 60)
# When it may be said: from three hours before the start until an hour after it.
RUNNING_LATE_FROM = dt.timedelta(hours=3)
RUNNING_LATE_UNTIL = dt.timedelta(hours=1)


def say_running_late(
    *,
    booking_ref: str,
    minutes: int,
    actor_public_id: str,
    decision: policy.Decision,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """The patient (or a guardian, or the clinic taking a phone call) says they will be about
    `minutes` late to a CONFIRMED appointment today; 0 takes it back. Only near the start time and
    before the clinic has recorded whether they came. It changes nothing else: the time is kept,
    and the clinic decides what to do. Saying the same thing again changes nothing."""
    now = utc_now(clock)
    if isinstance(minutes, bool) or minutes not in RUNNING_LATE_CHOICES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["minutes"])
    with transaction.atomic():
        booking = _own_booking(booking_ref)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_BOOKING,
            organization_public_id=booking.slot.organization_ref, subject_ref=booking.person_ref)
        if decision.role_code not in PATIENT_SIDE_ROLES | CONFIRMING_ROLES:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        starts = booking.slot.starts_at
        if (booking.status != BookingStatus.CONFIRMED or booking.attendance
                or not starts - RUNNING_LATE_FROM <= now <= starts + RUNNING_LATE_UNTIL):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)   # not confirmed, decided, or not now
        wanted = minutes or None
        if booking.running_late_minutes == wanted:
            return booking_dict(booking)                    # repeating is harmless
        booking.running_late_minutes = wanted
        booking.running_late_at = now if wanted else None
        booking.entity_version += 1
        booking.save(update_fields=["running_late_minutes", "running_late_at",
                                    "entity_version", "updated_at"])
        step = "running_late" if wanted else "running_late_off"
        _audit(actor_public_id, f"booking.{step}", "booking", booking.public_id)
        log_event(booking, step, state_from=booking.status, state_to=booking.status,
                  source=side_of(decision.role_code), actor_ref=actor_public_id, clock=clock)
        return booking_dict(booking)


# DEV-902: "I'm running behind" from the doctor: the choices in minutes; 0 says on time again.
DOCTOR_DELAY_CHOICES = (0, 10, 20, 30, 45, 60, 90)
# Which appointments it reaches: the doctor's confirmed ones not yet marked, from an hour ago
# to the end of that place's day.
DOCTOR_DELAY_SINCE = dt.timedelta(hours=1)
# The event that tells patients. Every new event needs the integration lead's and the clinical
# safety officer's approval on record (foundation/event_approvals.py), so it is published only once
# it is in the catalogue; until then the delay is shown in the apps and nobody is messaged. To turn
# it on: add it to event_catalog.EVENTS (as _BOOKING) and run scripts/approve_event.py.
DOCTOR_DELAY_EVENT = "booking.delayed.v1"


def doctor_day_bookings(*, provider_ref: str, clock: Clock | None = None) -> list[dict[str, Any]]:
    """The doctor's confirmed appointments still to see today (in each place's own time zone)."""
    return [booking_dict(b) for b in _doctor_day(provider_ref, utc_now(clock))]


def _doctor_day(provider_ref: str, now: dt.datetime) -> list[Booking]:
    rows = (Booking.objects.select_related("slot")
            .filter(slot__provider_ref=provider_ref, status=BookingStatus.CONFIRMED,
                    attendance="", slot__starts_at__gte=now - DOCTOR_DELAY_SINCE,
                    slot__starts_at__lt=now + dt.timedelta(hours=24), **_scope())
            .order_by("slot__starts_at"))
    out = []
    for b in rows:
        zone = ZoneInfo(b.slot.local_zone)
        if b.slot.starts_at.astimezone(zone).date() == now.astimezone(zone).date():
            out.append(b)
    return out


def say_doctor_behind(
    *,
    provider_ref: str,
    minutes: int,
    booking_refs: list[str],
    actor_public_id: str,
    clock: Clock | None = None,
) -> list[dict[str, Any]]:
    """The doctor says they are running about `minutes` behind (0: on time again). It goes on each
    of their appointments still to see today among `booking_refs` (the ones they may see). Times
    are kept; the clinic decides anything more. Once its event is approved, patients are told when
    the delay grows (a doctor catching up sends nothing); the same again changes nothing."""
    now = utc_now(clock)
    if isinstance(minutes, bool) or minutes not in DOCTOR_DELAY_CHOICES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["minutes"])
    wanted = minutes or None
    allowed = set(booking_refs)
    changed = []
    with transaction.atomic():
        for booking in _doctor_day(provider_ref, now):
            if booking.public_id not in allowed or booking.clinic_delay_minutes == wanted:
                continue
            grew = (wanted or 0) > (booking.clinic_delay_minutes or 0)
            booking.clinic_delay_minutes = wanted
            booking.clinic_delay_at = now if wanted else None
            booking.entity_version += 1
            booking.save(update_fields=["clinic_delay_minutes", "clinic_delay_at",
                                        "entity_version", "updated_at"])
            step = "clinic_delay" if wanted else "clinic_delay_off"
            _audit(actor_public_id, f"booking.{step}", "booking", booking.public_id)
            log_event(booking, step, state_from=booking.status, state_to=booking.status,
                      source=BookingEventSource.CLINIC.value, actor_ref=actor_public_id,
                      clock=clock)
            if grew and DOCTOR_DELAY_EVENT in EVENTS:
                _event(DOCTOR_DELAY_EVENT, booking, actor_ref=actor_public_id, side="clinic")
            changed.append(booking_dict(booking))
    return changed


# DEV-901: "I'm here" from the desk QR, from an hour before the start until an hour after.
CHECK_IN_FROM = dt.timedelta(hours=1)
CHECK_IN_UNTIL = dt.timedelta(hours=1)


def check_in_candidates(
    *, person_refs: list[str], location_ref: str, clock: Clock | None = None
) -> list[dict[str, Any]]:
    """These people's confirmed appointments at this place that may be checked in now."""
    now = utc_now(clock)
    rows = (Booking.objects.select_related("slot")
            .filter(person_ref__in=person_refs, status=BookingStatus.CONFIRMED,
                    attendance="", slot__location_ref=location_ref,
                    slot__starts_at__gte=now - CHECK_IN_UNTIL,
                    slot__starts_at__lte=now + CHECK_IN_FROM, **_scope())
            .order_by("slot__starts_at"))
    return [booking_dict(b) for b in rows]


def check_in(
    *,
    booking_ref: str,
    location_ref: str,
    actor_public_id: str,
    decision: policy.Decision,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """The patient (or a guardian) at the front desk says "I'm here" for a CONFIRMED appointment at
    this place, near its time. It records that they checked in; it is not attendance, which
    reception still records. Saying it again changes nothing."""
    now = utc_now(clock)
    with transaction.atomic():
        booking = _own_booking(booking_ref)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_BOOKING,
            organization_public_id=booking.slot.organization_ref, subject_ref=booking.person_ref)
        if decision.role_code not in PATIENT_SIDE_ROLES:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        starts = booking.slot.starts_at
        if (booking.status != BookingStatus.CONFIRMED or booking.attendance
                or booking.slot.location_ref != location_ref
                or not starts - CHECK_IN_FROM <= now <= starts + CHECK_IN_UNTIL):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if booking.checked_in_at is not None:
            return booking_dict(booking)                    # repeating is harmless
        booking.checked_in_at = now
        booking.entity_version += 1
        booking.save(update_fields=["checked_in_at", "entity_version", "updated_at"])
        _audit(actor_public_id, "booking.checked_in", "booking", booking.public_id)
        log_event(booking, "checked_in", state_from=booking.status, state_to=booking.status,
                  source=side_of(decision.role_code), actor_ref=actor_public_id, clock=clock)
        return booking_dict(booking)


def send_due_reminders(
    *, lead: dt.timedelta | None = None, limit: int = 200, clock: Clock | None = None
) -> int:
    """Remind patients of CONFIRMED appointments that start within `lead` and were not reminded yet.

    Runs for the bound tenant inside a transaction. Each booking is reminded once: the mark and the
    event are written together, and rows another worker holds are skipped, so two workers never
    send a second reminder. Returns how many were reminded."""
    now = utc_now(clock)
    window = lead if lead is not None else dt.timedelta(hours=settings.REMINDER_LEAD_HOURS)
    with transaction.atomic():
        due = list(
            Booking.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("slot")
            .filter(status=BookingStatus.CONFIRMED, reminder_sent_at__isnull=True,
                    slot__starts_at__gt=now, slot__starts_at__lte=now + window, **_scope())
            .order_by("slot__starts_at")[: max(1, min(limit, 1000))])
        for booking in due:
            booking.reminder_sent_at = now
            booking.entity_version += 1
            booking.save(update_fields=["reminder_sent_at", "entity_version", "updated_at"])
            _audit("system", "booking.reminder", "booking", booking.public_id)
            _event("booking.reminder.v1", booking)
            log_event(booking, "reminder_sent", state_from=booking.status,
                      state_to=booking.status, source="system", actor_ref="system", clock=clock)
        return len(due)


def get_slot(slot_ref: str) -> dict[str, Any]:
    slot = Slot.objects.filter(public_id=slot_ref, **_scope()).first()
    if slot is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return slot_dict(slot)


def list_bookings_for_provider(provider_ref: str, *, limit: int = 200) -> list[dict[str, Any]]:
    """Confirmed bookings on this doctor's times, oldest first. The caller checks access."""
    rows = Booking.objects.select_related("slot").filter(
        slot__provider_ref=provider_ref, status=BookingStatus.CONFIRMED, **_scope())
    return [booking_dict(b) for b in rows.order_by("slot__starts_at")[: max(1, min(limit, 500))]]


def get_booking(booking_ref: str) -> dict[str, Any]:
    """One booking as a dict. Callers must already be authorized to see it."""
    return booking_dict(_own_booking(booking_ref))


RECENT_PAST = dt.timedelta(days=1)   # yesterday's still counts as current: attendance is marked


def list_bookings(
    *, person_refs: list[str] | None = None, organization_ref: str = "", limit: int = 100,
    clock: Clock | None = None,
) -> list[dict[str, Any]]:
    """Bookings for these patients and/or this organization, oldest first. The caller has
    authorized each. Current and upcoming ones come first, so a clinic or patient with many old
    bookings still sees today's and the next ones (DEV-804); any room left is filled with the most
    recent past ones."""
    rows = Booking.objects.select_related("slot").filter(**_scope())
    if person_refs is not None and organization_ref:
        rows = rows.filter(
            Q(person_ref__in=person_refs) | Q(slot__organization_ref=organization_ref))
    elif person_refs is not None:
        rows = rows.filter(person_ref__in=person_refs)
    elif organization_ref:
        rows = rows.filter(slot__organization_ref=organization_ref)
    else:
        return []
    cap = max(1, min(limit, 200))
    since = utc_now(clock) - RECENT_PAST
    current = list(rows.filter(slot__starts_at__gte=since).order_by("slot__starts_at")[:cap])
    room = cap - len(current)
    past = list(rows.filter(slot__starts_at__lt=since).order_by("-slot__starts_at")[:room]) \
        if room > 0 else []
    return [booking_dict(b) for b in [*reversed(past), *current]]


def visits_since(
    organization_ref: str, person_refs: list[str], since: dt.date
) -> list[dict[str, str]]:
    """Wanted bookings (requested or confirmed) at this clinic for these patients on or after a
    day (UTC): person, service, start, and "missed" ("1" when the clinic recorded that the patient
    did not come, else ""). Shows whether a follow-up was booked (DEV-809), and whether that
    booked visit was then missed, so it counts as not booked (DEV-817)."""
    if not person_refs:
        return []
    start = dt.datetime.combine(since, dt.time(0, 0), tzinfo=dt.timezone.utc)
    rows = Booking.objects.select_related("slot").filter(
        person_ref__in=person_refs, status__in=ACTIVE_BOOKING,
        slot__organization_ref=organization_ref, slot__starts_at__gte=start, **_scope())
    return [{"person": b.person_ref, "service": b.slot.service_ref,
             "starts_at": b.slot.starts_at.isoformat(),
             "missed": "1" if b.attendance == Attendance.NO_SHOW else ""} for b in rows]


def follow_up_booking(note_ref: str) -> dict[str, str] | None:
    """DEV-818: the wanted booking (requested or confirmed, not missed) made for a note's
    follow-up (DEV-812), or None: its id, status and local start. One follow-up, one booking."""
    if not note_ref:
        return None
    row = Booking.objects.select_related("slot").filter(
        follow_up_note_ref=note_ref, status__in=ACTIVE_BOOKING, **_scope(),
    ).exclude(attendance=Attendance.NO_SHOW).order_by("-created_at").first()
    if row is None:
        return None
    slot = slot_dict(row.slot)
    return {"id": row.public_id, "status": row.status, "local_start": slot["local_start"]}


def patients_with_upcoming_visits(
    organization_ref: str, clock: Clock | None = None
) -> set[str]:
    """Patients with a visit at this clinic still to come that is wanted (requested or confirmed),
    asked of the database directly, so a busy clinic's later visits are never missed (DEV-368)."""
    if not organization_ref:
        return set()
    return set(Booking.objects.filter(
        slot__organization_ref=organization_ref, slot__starts_at__gte=utc_now(clock),
        status__in=[BookingStatus.REQUESTED, BookingStatus.CONFIRMED], **_scope(),
    ).values_list("person_ref", flat=True).distinct())


def in_flight_counts(organization_ref: str, clock: Clock | None = None) -> dict[str, int]:
    """Work at this clinic that is still to happen: bookings asked for and not yet confirmed, and
    confirmed ones still to come. Numbers only (GHE-04 AT-20: what a market being switched off
    leaves in the clinic's hands)."""
    live = Booking.objects.filter(
        slot__organization_ref=organization_ref, slot__starts_at__gte=utc_now(clock), **_scope())
    return {"requested": live.filter(status=BookingStatus.REQUESTED).count(),
            "confirmed": live.filter(status=BookingStatus.CONFIRMED).count()}


def booking_counts(clock: Clock | None = None) -> dict[str, int]:
    """Bookings by status, and how many future slots are still free. Numbers only."""
    scope = _scope()
    rows = Booking.objects.filter(**scope)
    return {
        "requested": rows.filter(status=BookingStatus.REQUESTED).count(),
        "confirmed": rows.filter(status=BookingStatus.CONFIRMED).count(),
        "cancelled": rows.filter(status=BookingStatus.CANCELLED).count(),
        "open_slots": sum(
            _open_slots(ref, utc_now(clock)).count()
            for ref in Slot.objects.filter(**scope).values_list("service_ref", flat=True).distinct()
        ),
    }


def today_counts(organization_ref: str, clock: Clock | None = None) -> dict[str, int]:
    """Appointments of this organization on today's clinic day (each by its own location's clock):
    confirmed ones, requests still waiting, and how many of those have not started yet.
    Numbers only, no patient."""
    now = utc_now(clock)
    rows = Booking.objects.select_related("slot").filter(
        slot__organization_ref=organization_ref, status__in=ACTIVE_BOOKING,
        slot__starts_at__gt=now - dt.timedelta(days=2),
        slot__starts_at__lt=now + dt.timedelta(days=2), **_scope())
    out = {"confirmed": 0, "waiting": 0, "still_to_come": 0}
    for b in rows:
        zone = get_zone(b.slot.local_zone)
        if b.slot.starts_at.astimezone(zone).date() != now.astimezone(zone).date():
            continue
        out["confirmed" if b.status == BookingStatus.CONFIRMED else "waiting"] += 1
        if b.slot.starts_at > now:
            out["still_to_come"] += 1
    return out


def provider_load(
    organization_ref: str, provider_refs: list[str], days: int = 14, clock: Clock | None = None
) -> dict[str, dict[str, Any]]:
    """For each doctor at an organization: confirmed appointments and free times in the next
    `days` days, and the start of the next appointment. Numbers and times only, no patient."""
    now = utc_now(clock)
    until = now + dt.timedelta(days=days)
    out: dict[str, dict[str, Any]] = {
        ref: {"upcoming": 0, "open_times": 0, "next_local": None, "next_zone": None}
        for ref in provider_refs}
    booked = Booking.objects.select_related("slot").filter(
        slot__organization_ref=organization_ref, slot__provider_ref__in=provider_refs,
        status=BookingStatus.CONFIRMED, slot__starts_at__gt=now, slot__starts_at__lt=until,
        **_scope()).order_by("slot__starts_at")
    for b in booked:
        row = out[b.slot.provider_ref]
        row["upcoming"] += 1
        if row["next_local"] is None:
            row["next_local"] = slot_dict(b.slot)["local_start"]
            row["next_zone"] = b.slot.local_zone
    taken = Booking.objects.filter(slot=OuterRef("pk"), status__in=ACTIVE_BOOKING)
    free = (
        Slot.objects.filter(
            organization_ref=organization_ref, provider_ref__in=provider_refs,
            status=SlotStatus.OPEN, starts_at__gt=now, starts_at__lt=until, **_scope())
        .annotate(is_taken=Exists(taken)).filter(is_taken=False)
        .values("provider_ref").annotate(n=Count("id")))
    for row in free:
        out[row["provider_ref"]]["open_times"] = row["n"]
    return out


def usual_confirmation_hours(
    days: int = 90, minimum: int = 5, clock: Clock | None = None
) -> dict[str, float]:
    """Per organization, the middle number of hours it took to confirm bookings made in the last
    `days` days. An organization with fewer than `minimum` confirmations is left out, so a handful
    of bookings can never be traced back to one patient. Numbers only."""
    since = utc_now(clock) - dt.timedelta(days=days)
    waits: dict[str, list[float]] = {}
    for org, created, confirmed in Booking.objects.filter(
        confirmed_at__isnull=False, created_at__gte=since, **_scope()
    ).values_list("slot__organization_ref", "created_at", "confirmed_at")[:20000]:
        if confirmed is not None:
            waits.setdefault(org, []).append((confirmed - created).total_seconds() / 3600)
    return {
        org: float(summarize(values)["median"] or 0.0)
        for org, values in waits.items() if len(values) >= minimum
    }


def waiting_requests(organization_ref: str, limit: int = 500) -> list[tuple[str, dt.datetime]]:
    """(booking id, when it was made) of the bookings of this organization still waiting for
    confirmation, oldest first."""
    rows = Booking.objects.filter(
        status=BookingStatus.REQUESTED, slot__organization_ref=organization_ref, **_scope()
    ).order_by("created_at").values_list("public_id", "created_at")
    return list(rows[: max(1, min(limit, 1000))])


def overdue_requests(
    hours: int, clock: Clock | None = None, organization_ref: str = "",
    cutoff: dt.datetime | None = None,
) -> int:
    """Requested bookings that have waited for confirmation for more than `hours` hours, for one
    organization when given, else for the whole customer. `cutoff` (the clinic's own, counting its
    opening hours: catalog.late_cutoff, DEV-367) replaces `hours` when given."""
    if cutoff is None:
        cutoff = utc_now(clock) - dt.timedelta(hours=hours)
    rows = Booking.objects.filter(
        status=BookingStatus.REQUESTED, created_at__lt=cutoff, **_scope())
    if organization_ref:
        rows = rows.filter(slot__organization_ref=organization_ref)
    return rows.count()


def _rate(missed: int, attended: int) -> float | None:
    """Share of recorded visits that were missed, 0 to 1; None when no visit was recorded yet."""
    recorded = missed + attended
    return round(missed / recorded, 3) if recorded else None


def report(
    organization_ref: str, since: dt.datetime, until: dt.datetime, zone: str = "UTC"
) -> dict[str, Any]:
    """Counts only, for one organization over a period: bookings made per day (dates on the
    clinic's own clock, `zone`; the period's ends are instants on that clock's midnights), their
    status now, how many past confirmed appointments were attended, missed or not yet recorded,
    and the busiest services. No patient is identified anywhere in the result."""
    scope = _scope()
    made = Booking.objects.filter(
        slot__organization_ref=organization_ref, created_at__gte=since, created_at__lt=until,
        **scope)
    clock_zone = get_zone(zone)
    per_day = {
        row["day"]: row["n"]
        for row in made.annotate(day=TruncDate("created_at", tzinfo=clock_zone))
        .values("day").annotate(n=Count("id"))
    }
    days: list[dict[str, Any]] = []
    cursor = since.astimezone(clock_zone).date()
    while cursor <= (until - dt.timedelta(seconds=1)).astimezone(clock_zone).date():
        days.append({"date": cursor.isoformat(), "count": per_day.get(cursor, 0)})
        cursor += dt.timedelta(days=1)
    status = {row["status"]: row["n"] for row in made.values("status").annotate(n=Count("id"))}
    held = Booking.objects.filter(
        slot__organization_ref=organization_ref, status=BookingStatus.CONFIRMED,
        slot__starts_at__gte=since, slot__starts_at__lt=min(until, utc_now()), **scope)
    attendance = {row["attendance"]: row["n"] for row in held.values("attendance").annotate(
        n=Count("id"))}
    busiest = made.values("slot__service_ref").annotate(n=Count("id")).order_by("-n")[:5]
    waited = [
        (confirmed - created).total_seconds() / 3600
        for created, confirmed in made.filter(confirmed_at__isnull=False).values_list(
            "created_at", "confirmed_at")[:5000]
        if confirmed is not None
    ]
    why = {row["cancel_reason"] or "none": row["n"] for row in made.filter(
        status=BookingStatus.CANCELLED).values("cancel_reason").annotate(n=Count("id"))}
    by_doctor: dict[str, dict[str, int]] = {}
    for row in held.values("slot__provider_ref", "attendance").annotate(n=Count("id")):
        mine = by_doctor.setdefault(
            row["slot__provider_ref"], {"attended": 0, "no_show": 0, "not_recorded": 0})
        mine[row["attendance"] or "not_recorded"] += row["n"]
    weekdays = [0] * 7                                  # Monday first, by the clinic's own clock
    coming = Booking.objects.filter(
        slot__organization_ref=organization_ref,
        status__in=[BookingStatus.REQUESTED, BookingStatus.CONFIRMED],
        slot__starts_at__gte=since, slot__starts_at__lt=until, **scope)
    for starts, zone in coming.values_list("slot__starts_at", "slot__local_zone")[:5000]:
        weekdays[starts.astimezone(get_zone(zone)).weekday()] += 1
    # How far ahead people book (days from booking to the appointment, bookings still wanted), and
    # how full the clinic's offered times were: the share of this period's open times that someone
    # holds. Counts and shares only.
    lead = [
        (starts - created).total_seconds() / 86400
        for created, starts in made.exclude(status=BookingStatus.CANCELLED).values_list(
            "created_at", "slot__starts_at")[:5000]
        if starts >= created
    ]
    offered = Slot.objects.filter(
        organization_ref=organization_ref, status=SlotStatus.OPEN,
        starts_at__gte=since, starts_at__lt=until, **scope)
    offered_count = offered.count()
    taken_count = offered.filter(bookings__status__in=[
        BookingStatus.REQUESTED, BookingStatus.CONFIRMED]).distinct().count()
    total_made = sum(status.values())
    recorded_visits = attendance.get("attended", 0) + attendance.get("no_show", 0)
    return {
        "lead_time_days": summarize(lead),
        "utilisation": {
            "offered": offered_count, "taken": taken_count,
            "rate": round(taken_count / offered_count, 3) if offered_count else None},
        "cancel_rate": round(status.get("cancelled", 0) / total_made, 3) if total_made else None,
        "no_show_rate": _rate(attendance.get("no_show", 0), attendance.get("attended", 0))
        if recorded_visits else None,
        "by_weekday": weekdays,
        "by_doctor": [
            {"provider_ref": ref, **n, "no_show_rate": _rate(n["no_show"], n["attended"])}
            for ref, n in sorted(by_doctor.items(), key=lambda kv: (-sum(kv[1].values()), kv[0]))],
        "per_day": days, "total": sum(status.values()), "cancel_reasons": why,
        "status": {k: status.get(k, 0) for k in ("requested", "confirmed", "cancelled")},
        "attendance": {"attended": attendance.get("attended", 0),
                       "no_show": attendance.get("no_show", 0),
                       "not_recorded": attendance.get("", 0)},
        "busiest_services": [{"service_ref": r["slot__service_ref"], "count": r["n"]}
                             for r in busiest],
        "hours_to_confirm": summarize(waited),
    }


FORECAST_DAYS = 7
FORECAST_HISTORY_DAYS = 56          # eight weeks of past appointments
FORECAST_MIN_HISTORY_DAYS = 14      # under two weeks of history there is nothing fair to average
FORECAST_MIN_BOOKINGS = 10          # and a handful of bookings is too few to call anything usual


def enough_history(history_days: int, past_bookings: int) -> bool:
    return history_days >= FORECAST_MIN_HISTORY_DAYS and past_bookings >= FORECAST_MIN_BOOKINGS


def usual_by_weekday(
    past: dict[dt.date, int], today: dt.date, history_days: int
) -> dict[int, float]:
    """The average number of appointments on each weekday (Monday = 0) over the last `history_days`
    days before `today`. Days with no appointment count as zero. A simple average, not a trained
    model: it says what a normal Tuesday looked like, nothing more."""
    totals = [0] * 7
    seen = [0] * 7
    for back in range(1, history_days + 1):
        day = today - dt.timedelta(days=back)
        totals[day.weekday()] += past.get(day, 0)
        seen[day.weekday()] += 1
    return {w: round(totals[w] / seen[w], 1) if seen[w] else 0.0 for w in range(7)}


def forecast_week(organization_ref: str, clock: Clock | None = None) -> dict[str, Any]:
    """For each of the next seven days: appointments already booked and what that weekday usually
    has (the clinic's own clock). Counts only. Says so plainly when there is too little history."""
    scope = _scope()
    now = utc_now(clock)
    start = now - dt.timedelta(days=FORECAST_HISTORY_DAYS + 1)
    end = now + dt.timedelta(days=FORECAST_DAYS + 2)
    rows = Booking.objects.filter(
        slot__organization_ref=organization_ref,
        status__in=[BookingStatus.REQUESTED, BookingStatus.CONFIRMED],
        slot__starts_at__gte=start, slot__starts_at__lt=end, **scope,
    ).values_list("slot__starts_at", "slot__local_zone")[:20000]
    per_day: dict[dt.date, int] = {}
    for starts, zone in rows:
        local = starts.astimezone(get_zone(zone)).date()
        per_day[local] = per_day.get(local, 0) + 1
    taken = Booking.objects.filter(slot=OuterRef("pk"), status__in=ACTIVE_BOOKING)
    open_now = (
        Slot.objects.filter(
            organization_ref=organization_ref, status=SlotStatus.OPEN, starts_at__gt=now,
            starts_at__lt=end, **scope)
        .annotate(is_taken=Exists(taken))
        .filter(is_taken=False)
        .values_list("starts_at", "local_zone")[:20000]
    )
    free: dict[dt.date, int] = {}
    for starts, zone in open_now:
        local = starts.astimezone(get_zone(zone)).date()
        free[local] = free.get(local, 0) + 1
    today = now.date()
    past_days = [d for d in per_day if d < today]
    history = (today - min(past_days)).days if past_days else 0
    enough = enough_history(history, sum(per_day[d] for d in past_days))
    usual = usual_by_weekday(per_day, today, min(history, FORECAST_HISTORY_DAYS)) if enough else {}
    days = []
    for ahead in range(FORECAST_DAYS):
        day = today + dt.timedelta(days=ahead)
        days.append({
            "date": day.isoformat(), "weekday": day.weekday(), "booked": per_day.get(day, 0),
            "open": free.get(day, 0),
            "usual": usual.get(day.weekday()) if enough else None,
        })
    return {"enough_history": enough, "history_days": history, "days": days}


def monthly_activity(
    person_refs: list[str], clock: Clock | None = None, months: int = 12
) -> dict[str, dict[str, tuple[int, int]]]:
    """For these patients, by month ("YYYY-MM"): {month: {person: (bookings, visits)}}. Bookings
    are requested or confirmed appointments; a visit is one marked attended. Only for the
    platform's own counting of an employer programme (DEV-312): the result is combined into totals
    and never shown for one person."""
    if not person_refs:
        return {}
    since = utc_now(clock) - dt.timedelta(days=31 * (months + 1))
    rows = Booking.objects.select_related("slot").filter(
        person_ref__in=person_refs, status__in=ACTIVE_BOOKING, slot__starts_at__gte=since,
        **_scope())
    out: dict[str, dict[str, tuple[int, int]]] = {}
    for b in rows:
        month = b.slot.starts_at.strftime("%Y-%m")
        bookings, visits = out.setdefault(month, {}).get(b.person_ref, (0, 0))
        out[month][b.person_ref] = (
            bookings + 1, visits + (1 if b.attendance == Attendance.ATTENDED else 0))
    return out



def future_bookings_of(person_ref: str) -> list[str]:
    """This patient's bookings that are still open and not yet started (DEV-333)."""
    return list(
        Booking.objects.filter(
            person_ref=person_ref, status__in=ACTIVE_BOOKING, slot__starts_at__gt=utc_now(),
            **_scope(),
        ).values_list("public_id", flat=True)
    )


def weekly_activity(
    organization_ref: str | None, *, weeks_back: int = 8, weeks_ahead: int = 4,
    clock: Clock | None = None,
) -> list[dict[str, Any]]:
    """Appointments per week (Monday to Sunday, UTC), for the last `weeks_back` weeks and the next
    `weeks_ahead` (DEV-375): booked (not cancelled), attended and missed. Counts only, never a
    patient. `organization_ref` None counts the whole customer."""
    now = utc_now(clock)
    monday = (now - dt.timedelta(days=now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0)
    first = monday - dt.timedelta(weeks=weeks_back)
    last = monday + dt.timedelta(weeks=weeks_ahead)
    rows = Booking.objects.filter(slot__starts_at__gte=first, slot__starts_at__lt=last,
                                  **_scope()).exclude(status=BookingStatus.CANCELLED)
    if organization_ref is not None:
        rows = rows.filter(slot__organization_ref=organization_ref)
    weeks: list[dict[str, Any]] = [
        {"week": (first + dt.timedelta(weeks=i)).date().isoformat(), "booked": 0,
              "attended": 0, "missed": 0, "future": first + dt.timedelta(weeks=i) >= monday}
             for i in range(weeks_back + weeks_ahead)]
    for starts, attendance in rows.values_list("slot__starts_at", "attendance"):
        i = (starts - first).days // 7
        if 0 <= i < len(weeks):
            weeks[i]["booked"] += 1
            if attendance == Attendance.ATTENDED:
                weeks[i]["attended"] += 1
            elif attendance == Attendance.NO_SHOW:
                weeks[i]["missed"] += 1
    return weeks

