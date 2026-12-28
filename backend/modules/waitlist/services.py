"""Joining and leaving the waiting list, and offering people the times that open up.

Joining and leaving need a policy RECEIPT for exactly this actor, operation, organization and
patient (the same `write:booking` the patient already needs to book). The list is worked by events:
when times open (the scheduling module says so) the oldest people waiting are told, and when a
patient books the service their entry closes. Every change is audited.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.outbox import emit
from foundation.stats import summarize
from foundation.timeutil import Clock, utc_now
from modules.catalog import api as catalog
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy
from modules.scheduling import api as scheduling
from modules.trust import api as trust

from .models import (
    OPEN_STATES,
    CloseReason,
    PriorityReason,
    WaitEntry,
    WaitPriority,
    WaitRule,
    WaitState,
)

# The same right as booking: being on the list is a way of asking to book.
WRITE_BOOKING = "write:booking"
MAX_OFFERS_PER_OPENING = 20
MAX_OFFER_HOURS = 168                    # a clinic's own offer window: 1 hour to a week


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _audit(by: str, action: str, ref: str) -> None:
    record(actor_ref=by, action=action, object_type="waitlist", object_ref=ref,
           outcome=AuditOutcome.ALLOWED)


def entry_dict(e: WaitEntry) -> dict[str, Any]:
    return {
        "public_id": e.public_id, "person_ref": e.person_ref, "service_ref": e.service_ref,
        "organization_ref": e.organization_ref, "state": e.state,
        "offered_at": e.offered_at.isoformat() if e.offered_at else None,
        "closed_reason": e.closed_reason, "created_at": e.created_at.isoformat(),
        "priority": int(e.priority), "priority_reason": e.priority_reason,
        "referral_ref": e.referral_ref,
    }


def _event(event_type: str, e: WaitEntry, *, actor_ref: str = "") -> None:
    """Which entry changed and where it now stands: nothing about the patient or the service."""
    payload = {"entry_ref": e.public_id, "state": e.state}
    if actor_ref:
        payload["actor_ref"] = actor_ref
    emit(event_type=event_type, aggregate_type="waitlist", aggregate_ref=e.public_id,
         payload=payload)


def _own(entry_ref: str) -> WaitEntry:
    found = WaitEntry.objects.filter(public_id=entry_ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


def join(
    *, person_ref: str, service_ref: str, actor_public_id: str, decision: policy.Decision,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Put a patient on the list for a service that has no free time right now."""
    service = catalog.get_service(service_ref)
    policy.check_receipt(
        decision, actor_public_id=actor_public_id, operation=WRITE_BOOKING,
        organization_public_id=service["organization_ref"], subject_ref=person_ref)
    if not catalog.is_offered(service):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["service"])
    if scheduling.list_open_slots(service_ref, limit=1, clock=clock):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["service"])   # just book a time
    try:
        with transaction.atomic():
            entry = WaitEntry.objects.create(
                person_ref=person_ref, service_ref=service_ref,
                organization_ref=service["organization_ref"], joined_by_ref=actor_public_id,
                **_scope())
            trust.link_person_to_site(person_ref, service["organization_ref"], "waitlist")
            _audit(actor_public_id, "waitlist.join", entry.public_id)
            # References only: which entry, and that it is waiting (DEV-395).
            emit(event_type="waitlist.joined.v1", aggregate_type="waitlist",
                 aggregate_ref=entry.public_id,
                 payload={"entry_ref": entry.public_id, "state": entry.state})
            return entry_dict(entry)
    except IntegrityError:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None            # already on the list


def add_for_referral(
    *, person_ref: str, service_ref: str, referral_ref: str, urgent: bool, actor_public_id: str,
) -> dict[str, Any]:
    """The receiving clinic accepted a referral (DEV-750): the patient waits for a time at that
    service, urgent ahead of routine, and is offered open times like anyone else on the list. Unlike
    `join` this is not refused when a time is free: the offer goes to them, and reception sees why
    they are here. Already waiting for it: that entry is kept (raised to urgent if this one is).
    The caller is the referral module, after an authorised clinician accepted."""
    service = catalog.get_service(service_ref)
    priority = WaitPriority.URGENT if urgent else WaitPriority.ROUTINE
    reason = PriorityReason.CLINICAL_URGENCY if urgent else ""
    with transaction.atomic():
        entry = (WaitEntry.objects.select_for_update()
                 .filter(person_ref=person_ref, service_ref=service_ref,
                         state__in=[s.value for s in OPEN_STATES], **_scope()).first())
        if entry is None:
            entry = WaitEntry.objects.create(
                person_ref=person_ref, service_ref=service_ref,
                organization_ref=service["organization_ref"], joined_by_ref=actor_public_id,
                priority=priority, priority_reason=reason, prioritized_by_ref=(
                    actor_public_id if urgent else ""),
                referral_ref=referral_ref, **_scope())
            trust.link_person_to_site(person_ref, service["organization_ref"], "waitlist")
            _audit(actor_public_id, "waitlist.join_for_referral", entry.public_id)
            emit(event_type="waitlist.joined.v1", aggregate_type="waitlist",
                 aggregate_ref=entry.public_id,
                 payload={"entry_ref": entry.public_id, "state": entry.state})
        elif urgent and entry.priority < priority:
            entry.priority, entry.priority_reason = priority, reason
            entry.prioritized_by_ref = actor_public_id
            entry.referral_ref = entry.referral_ref or referral_ref
            entry.entity_version += 1
            entry.save(update_fields=["priority", "priority_reason", "prioritized_by_ref",
                                      "referral_ref", "entity_version", "updated_at"])
        return entry_dict(entry)


def leave(
    *, entry_ref: str, actor_public_id: str, decision: policy.Decision
) -> dict[str, Any]:
    with transaction.atomic():
        entry = _own(entry_ref)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_BOOKING,
            organization_public_id=entry.organization_ref, subject_ref=entry.person_ref)
        if entry.state == WaitState.CLOSED:
            return entry_dict(entry)                                       # repeating is harmless
        entry.state = WaitState.CLOSED
        entry.closed_reason = CloseReason.LEFT
        entry.entity_version += 1
        entry.save(update_fields=["state", "closed_reason", "entity_version", "updated_at"])
        _audit(actor_public_id, "waitlist.leave", entry.public_id)
        _closed(entry)
        _event("waitlist.left.v1", entry, actor_ref=actor_public_id)
        return entry_dict(entry)


def get_entry(entry_ref: str) -> dict[str, Any]:
    return entry_dict(_own(entry_ref))


def offer_hours_for(organization_ref: str, service_ref: str = "") -> int:
    """How long a person has to use an offered time: the service's own rule, else the clinic's,
    else the product default."""
    found = dict(WaitRule.objects.filter(
        organization_ref=organization_ref, service_ref__in={"", service_ref}, **_scope()
    ).values_list("service_ref", "offer_hours"))
    return int(found.get(service_ref) or found.get("") or settings.WAITLIST_OFFER_HOURS)


def service_rules(organization_ref: str) -> dict[str, int]:
    """The services of this clinic that have their own window: {service_ref: hours}."""
    rows = WaitRule.objects.filter(
        organization_ref=organization_ref, offer_hours__isnull=False, **_scope()
    ).exclude(service_ref="")
    return {ref: hours for ref, hours in rows.values_list("service_ref", "offer_hours") if hours}


def set_offer_hours(organization_ref: str, hours: Any, *, by: str, service_ref: str = "") -> int:
    """Set the offer window (1 to 168 hours) for one service, or for the whole clinic when no
    service is named. None goes back to the rule above it. Returns the window now in force. The
    caller has checked that the service belongs to this clinic."""
    if hours is not None and (
            isinstance(hours, bool) or not isinstance(hours, int)
            or not 1 <= hours <= MAX_OFFER_HOURS):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["waitlist_offer_hours"])
    with transaction.atomic():
        rule, _ = WaitRule.objects.get_or_create(
            organization_ref=organization_ref, service_ref=service_ref,
            defaults={"offer_hours": hours}, **_scope())
        if rule.offer_hours != hours:
            rule.offer_hours = hours
            rule.entity_version += 1
            rule.save(update_fields=["offer_hours", "entity_version", "updated_at"])
        _audit(by, "waitlist.set_offer_hours", rule.public_id)
    return offer_hours_for(organization_ref, service_ref)


def list_entries(
    *, person_refs: list[str] | None = None, organization_ref: str = "", open_only: bool = True,
    limit: int = 200, page: Any = None,
) -> list[dict[str, Any]]:
    """Newest first. The caller has authorized each patient or organization it asks for."""
    from foundation import pagination

    rows = WaitEntry.objects.filter(**_scope())
    if open_only:
        rows = rows.filter(state__in=OPEN_STATES)
    if person_refs is not None:
        rows = rows.filter(person_ref__in=person_refs)
    if organization_ref:
        rows = rows.filter(organization_ref=organization_ref)
    found = (
        pagination.apply(rows, page)
        if page is not None
        else list(rows.order_by("-created_at")[: max(1, min(limit, 500))])
    )
    return [entry_dict(e) for e in found]


def set_priority(
    *, entry_ref: str, priority: Any, reason: Any, actor_public_id: str,
    decision: policy.Decision,
) -> dict[str, Any]:
    """Clinic staff move someone up (or back down) the queue for a service (DEV-366). Anything
    above routine needs a reason code (`PriorityReason`). Only an entry still waiting or offered
    can change. The caller must be clinic staff: a patient never ranks themselves."""
    if (isinstance(priority, bool) or not isinstance(priority, int)
            or priority not in WaitPriority.values):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["priority"])
    reason = reason if isinstance(reason, str) else ""
    if priority == WaitPriority.ROUTINE:
        reason = ""
    elif reason not in PriorityReason.values:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["reason"])
    with transaction.atomic():
        entry = WaitEntry.objects.select_for_update().filter(
            public_id=entry_ref, **_scope()).first()
        if entry is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_BOOKING,
            organization_public_id=entry.organization_ref, subject_ref=entry.person_ref)
        if entry.state not in OPEN_STATES:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if entry.priority == priority and entry.priority_reason == reason:
            return entry_dict(entry)                                       # repeating is harmless
        entry.priority, entry.priority_reason = priority, reason
        entry.prioritized_by_ref = actor_public_id
        entry.entity_version += 1
        entry.save(update_fields=[
            "priority", "priority_reason", "prioritized_by_ref", "entity_version", "updated_at"])
        _audit(actor_public_id, "waitlist.set_priority", entry.public_id)
        return entry_dict(entry)


def waiting_counts(organization_ref: str = "") -> dict[str, int]:
    """How many people are waiting for each service: {service_ref: n}. Numbers only."""
    rows = WaitEntry.objects.filter(state=WaitState.WAITING, **_scope())
    if organization_ref:
        rows = rows.filter(organization_ref=organization_ref)
    out: dict[str, int] = {}
    for service_ref in rows.values_list("service_ref", flat=True):
        out[service_ref] = out.get(service_ref, 0) + 1
    return out


def offer_open_times(service_ref: str, *, clock: Clock | None = None) -> int:
    """Tell the people waiting longest that a time opened up: one person for each free time, so
    nobody is told about a time that is already gone. Each person is told once. Runs in the
    worker, for the bound tenant. Returns how many were told."""
    now = utc_now(clock)
    free = len(scheduling.list_open_slots(
        service_ref, limit=MAX_OFFERS_PER_OPENING, clock=clock))
    already = WaitEntry.objects.filter(
        service_ref=service_ref, state=WaitState.OFFERED, **_scope()).count()
    room = max(0, min(free, MAX_OFFERS_PER_OPENING) - already)   # free times nobody was told about
    if room == 0:
        return 0
    with transaction.atomic():
        queue = list(
            WaitEntry.objects.select_for_update(skip_locked=True)
            .filter(service_ref=service_ref, state=WaitState.WAITING, **_scope())
            .order_by("-priority", "created_at")[:room])     # most urgent first
        for entry in queue:
            entry.state = WaitState.OFFERED
            entry.offered_at = now
            entry.entity_version += 1
            entry.save(update_fields=["state", "offered_at", "entity_version", "updated_at"])
            _audit("system", "waitlist.offer", entry.public_id)
            _event("waitlist.offered.v1", entry)
        return len(queue)


def _closed(entry: WaitEntry, booking_ref: str = "") -> None:
    """The entry closed, and why (DEV-407: the waiting-list journey follows it). References only."""
    payload = {"entry_ref": entry.public_id, "state": entry.state, "reason": entry.closed_reason}
    if booking_ref:
        payload["booking_ref"] = booking_ref
    emit(event_type="waitlist.closed.v1", aggregate_type="waitlist",
         aggregate_ref=entry.public_id, payload=payload)


def close_for_booking(person_ref: str, service_ref: str, booking_ref: str = "") -> int:
    """The patient booked this service: their open entry is done."""
    with transaction.atomic():
        entries = list(WaitEntry.objects.select_for_update().filter(
            person_ref=person_ref, service_ref=service_ref, state__in=OPEN_STATES, **_scope()))
        for entry in entries:
            entry.state = WaitState.CLOSED
            entry.closed_reason = CloseReason.BOOKED
            entry.entity_version += 1
            entry.save(update_fields=["state", "closed_reason", "entity_version", "updated_at"])
            _audit("system", "waitlist.booked", entry.public_id)
            _closed(entry, booking_ref)
            _event("waitlist.booked.v1", entry)
        return len(entries)


def close_for_death(person_ref: str) -> int:
    """The patient is recorded as having died (DEV-343): every open entry closes, so no time is
    offered to them. Returns how many closed."""
    with transaction.atomic():
        entries = list(WaitEntry.objects.select_for_update().filter(
            person_ref=person_ref, state__in=OPEN_STATES, **_scope()))
        for entry in entries:
            entry.state = WaitState.CLOSED
            entry.closed_reason = CloseReason.DIED
            entry.entity_version += 1
            entry.save(update_fields=["state", "closed_reason", "entity_version", "updated_at"])
            _audit("system", "waitlist.closed_patient_died", entry.public_id)
            _closed(entry)
        return len(entries)


def expire_old_offers(*, older_than: dt.timedelta | None = None, clock: Clock | None = None) -> int:
    """An offer nobody used goes back to waiting after a while, so the next free time can be
    offered again. The window is each clinic's own (`set_offer_hours`) unless `older_than` says
    otherwise. Runs in the worker for the bound tenant."""
    now = utc_now(clock)
    windows: dict[tuple[str, str], dt.timedelta] = {}

    def window(org: str, service: str) -> dt.timedelta:
        if older_than is not None:
            return older_than
        if (org, service) not in windows:
            windows[org, service] = dt.timedelta(hours=offer_hours_for(org, service))
        return windows[org, service]

    with transaction.atomic():
        offered = WaitEntry.objects.select_for_update(skip_locked=True).filter(
            state=WaitState.OFFERED, offered_at__isnull=False, **_scope())
        stale = [e for e in offered
                 if e.offered_at is not None
                 and e.offered_at <= now - window(e.organization_ref, e.service_ref)]
        for entry in stale:
            entry.state = WaitState.WAITING
            entry.offered_at = None
            entry.entity_version += 1
            entry.save(update_fields=["state", "offered_at", "entity_version", "updated_at"])
            _event("waitlist.returned.v1", entry)
        return len(stale)


def report(organization_ref: str, since: dt.datetime, until: dt.datetime) -> dict[str, Any]:
    """Counts for this organization's waiting lists: people who joined in the period, how many of
    them booked or left since, how many are waiting right now (whenever they joined), and how long
    those who booked had waited (in hours, from joining to booking)."""
    rows = WaitEntry.objects.filter(organization_ref=organization_ref, **_scope())
    joined = rows.filter(created_at__gte=since, created_at__lt=until)
    booked = joined.filter(closed_reason=CloseReason.BOOKED)
    waited = [
        (closed - created).total_seconds() / 3600
        for created, closed in booked.values_list("created_at", "updated_at")[:5000]
        if closed >= created
    ]
    return {
        "joined": joined.count(),
        "booked": booked.count(),
        "left": joined.filter(closed_reason=CloseReason.LEFT).count(),
        "waiting_now": rows.filter(state__in=OPEN_STATES).count(),
        "hours_to_book": summarize(waited),
    }


def weekly_flow(organization_ref: str | None, *, weeks_back: int = 8,
                clock: Clock | None = None) -> dict[str, Any]:
    """The waiting list per week (DEV-375): how many joined, how many left it (booked or gave up),
    and how many wait now. Counts only. A closing is dated by the entry's last change."""
    now = utc_now(clock)
    monday = (now - dt.timedelta(days=now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0)
    first = monday - dt.timedelta(weeks=weeks_back - 1)
    rows = WaitEntry.objects.filter(**_scope())
    if organization_ref is not None:
        rows = rows.filter(organization_ref=organization_ref)
    weeks: list[dict[str, Any]] = [
        {"week": (first + dt.timedelta(weeks=i)).date().isoformat(), "joined": 0,
              "booked": 0, "left": 0} for i in range(weeks_back)]
    for created in rows.filter(created_at__gte=first).values_list("created_at", flat=True):
        i = (created - first).days // 7
        if 0 <= i < weeks_back:
            weeks[i]["joined"] += 1
    for changed, reason in rows.filter(state=WaitState.CLOSED, updated_at__gte=first).values_list(
            "updated_at", "closed_reason"):
        i = (changed - first).days // 7
        if 0 <= i < weeks_back:
            weeks[i]["booked" if reason == CloseReason.BOOKED else "left"] += 1
    return {"weeks": weeks, "waiting_now": rows.filter(state__in=OPEN_STATES).count()}

