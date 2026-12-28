"""Reading notifications and marking them read.

Who may see a patient's notifications is decided by the policy engine (`read:comms` for that
patient); the HTTP layer asks first and passes the allowed people in. Marking one read needs a
policy receipt for `write:comms`, like every other change.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any
from zoneinfo import ZoneInfo, available_timezones

from django.db import transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.mail import cancel_queued
from foundation.texts import cancel_texts_to
from foundation.timeutil import Clock, utc_now
from modules.catalog import api as catalog
from modules.evidence.api import AuditOutcome, record
from modules.jurisdiction import api as jurisdiction
from modules.policy import api as policy
from modules.trust import api as trust

from .models import EmailPreference, Notification, ReportSchedule

WRITE_COMMS = "write:comms"


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def notification_dict(n: Notification) -> dict[str, Any]:
    return {
        "public_id": n.public_id, "person_ref": n.person_ref, "kind": n.kind, "title": n.title,
        "body": n.body, "booking_ref": n.booking_ref, "created_at": n.created_at.isoformat(),
        "read_at": n.read_at.isoformat() if n.read_at else None,
    }


def list_for_persons(person_refs: list[str], *, limit: int = 50) -> list[dict[str, Any]]:
    """Newest first. The caller has already been authorized for each of these patients."""
    if not person_refs:
        return []
    rows = Notification.objects.filter(person_ref__in=person_refs, **_scope())
    return [notification_dict(n) for n in rows.order_by("-created_at")[: max(1, min(limit, 200))]]


def unread_count(person_refs: list[str]) -> int:
    if not person_refs:
        return 0
    return Notification.objects.filter(
        person_ref__in=person_refs, read_at__isnull=True, **_scope()).count()


def get_notification(notification_ref: str) -> dict[str, Any]:
    n = Notification.objects.filter(public_id=notification_ref, **_scope()).first()
    if n is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return notification_dict(n)


def mark_read(
    *, notification_ref: str, actor_public_id: str, decision: policy.Decision,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Mark one notification read. Needs a receipt for write:comms for that patient. Repeating
    it is harmless and keeps the first read time."""
    with transaction.atomic():
        n = Notification.objects.select_for_update().filter(
            public_id=notification_ref, **_scope()).first()
        if n is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_COMMS,
            organization_public_id=None, subject_ref=n.person_ref,
        )
        if n.read_at is None:
            n.read_at = utc_now(clock)
            n.entity_version += 1
            n.save(update_fields=["read_at", "entity_version", "updated_at"])
            record(actor_ref=actor_public_id, action="notification.read",
                   object_type="notification", object_ref=n.public_id,
                   outcome=AuditOutcome.ALLOWED)
        return notification_dict(n)


def email_notices_enabled(actor_ref: str) -> bool:
    """Has this login asked for emails about its own care? Off by default."""
    return EmailPreference.objects.filter(
        actor_ref=actor_ref, enabled=True, **_scope()).exists()


_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _minutes(value: object, field: str) -> int:
    match = _HHMM.match(value) if isinstance(value, str) else None
    if match is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])
    return int(match.group(1)) * 60 + int(match.group(2))


def _clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def quiet_hours_of(actor_ref: str) -> dict[str, str] | None:
    """The login's quiet window as {"start", "end", "zone"}, or None when it has none."""
    row = EmailPreference.objects.filter(actor_ref=actor_ref, **_scope()).first()
    if row is None or row.quiet_start is None or row.quiet_end is None:
        return None
    return {"start": _clock(row.quiet_start), "end": _clock(row.quiet_end), "zone": row.quiet_zone}


def set_quiet_hours(
    actor_ref: str, start: object, end: object, zone: object
) -> dict[str, str] | None:
    """Set the quiet window ("HH:MM" start and end, an IANA time zone) or clear it with all three
    None. Start and end must differ; a window may cross midnight. Audited. TEMPORARY rule
    (DEV-181): only routine reminder emails wait; urgent notices and in-app notices never do."""
    clearing = start is None and end is None and zone is None
    if not clearing:
        first, last = _minutes(start, "start"), _minutes(end, "end")
        if first == last:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["end"])
        if not isinstance(zone, str) or len(zone) > 40 or zone not in available_timezones():
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["zone"])
    with transaction.atomic():
        ctx = require_context()
        values = ({"quiet_start": None, "quiet_end": None, "quiet_zone": ""} if clearing else
                  {"quiet_start": first, "quiet_end": last, "quiet_zone": zone})
        EmailPreference.objects.update_or_create(
            actor_ref=actor_ref, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, defaults=values)
        record(actor_ref=actor_ref,
               action="comms.quiet_hours_cleared" if clearing else "comms.quiet_hours_set",
               object_type="actor", object_ref=actor_ref, outcome=AuditOutcome.ALLOWED)
    return quiet_hours_of(actor_ref)


def effective_quiet_hours(
    actor_ref: str, organization_ref: str = ""
) -> dict[str, str] | None:
    """The quiet window that applies to this person's routine reminders (GHE-16 TC30, DEV-642),
    and where it came from: their own, else their clinic's, else their country's pack. The clinic's
    is read on the clinic's clock (its time zone), the country's on the pack's. {"start", "end",
    "zone", "source"}, or None when nobody has set any."""
    own = quiet_hours_of(actor_ref)
    if own is not None:
        return {**own, "source": "own"}
    if organization_ref:
        clinic = trust.clinic_quiet_hours_of(organization_ref)
        zone = catalog.organization_zone(organization_ref)["zone"] if clinic is not None else ""
        if clinic is not None and zone:          # no known zone: the country's window applies
            return {**clinic, "zone": zone, "source": "clinic"}
    ctx = require_context()
    country = jurisdiction.customer_quiet_hours(ctx.tenant_id)
    return {**country, "source": "country"} if country else None


def next_allowed_send(
    actor_ref: str, now: dt.datetime, organization_ref: str = ""
) -> dt.datetime:
    """When a routine email may go out: now, or the moment the quiet window ends if `now` falls
    inside it. The end is a wall-clock time in the window's zone, so a clock change cannot move it
    onto the wrong side of the window."""
    window = effective_quiet_hours(actor_ref, organization_ref)
    if window is None:
        return now
    zone = ZoneInfo(window["zone"])
    local = now.astimezone(zone)
    first, last = _minutes(window["start"], "start"), _minutes(window["end"], "end")
    at = local.hour * 60 + local.minute
    inside = first <= at < last if first < last else (at >= first or at < last)
    if not inside:
        return now
    day = local.date()
    if first >= last and at >= first:                     # after midnight comes the end
        day += dt.timedelta(days=1)
    return _wall_clock_end(day, last, zone, now)


def _wall_clock_end(day: dt.date, minutes: int, zone: ZoneInfo, now: dt.datetime) -> dt.datetime:
    """The moment the wall clock in `zone` reaches `minutes` past midnight on `day` (GHE-16 TC40).
    On the night the clocks go back that time happens twice: the later one is used when `now` is
    already past the first (the person is in the repeated hour, still inside their window). On the
    night they go forward it never happens: the window ends when the clocks jump past it."""
    wall = dt.datetime.combine(day, dt.time(minutes // 60, minutes % 60))
    first = wall.replace(tzinfo=zone).astimezone(dt.timezone.utc)
    later = wall.replace(tzinfo=zone, fold=1).astimezone(dt.timezone.utc)
    if first.astimezone(zone).replace(tzinfo=None) != wall:      # skipped by the clocks
        at = min(first, later)
        while at.astimezone(zone).replace(tzinfo=None) < wall:   # at most the skipped hour
            at += dt.timedelta(minutes=1)
        return at
    return later if first <= now < later else first


def texts_enabled(actor_ref: str) -> bool:
    """Has this login asked for text messages too? Off by default (DEV-194)."""
    return EmailPreference.objects.filter(
        actor_ref=actor_ref, texts_enabled=True, **_scope()).exists()


def set_texts(actor_ref: str, enabled: bool) -> bool:
    """The login turns text messages on or off. Audited."""
    with transaction.atomic():
        ctx = require_context()
        EmailPreference.objects.update_or_create(
            actor_ref=actor_ref, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
            defaults={"texts_enabled": enabled})
        record(actor_ref=actor_ref, action="comms.texts_on" if enabled else "comms.texts_off",
               object_type="actor", object_ref=actor_ref, outcome=AuditOutcome.ALLOWED)
        if not enabled:                      # TC37: an update text already waiting does not go out
            person = trust.own_person_of(actor_ref)
            phone = (trust.get_person_profiles([person]).get(person) or {}).get("phone", "") \
                if person else ""
            if phone and cancel_texts_to(phone, kind="patient_update", tenant_id=ctx.tenant_id):
                record(actor_ref=actor_ref, action="comms.queued_texts_cancelled",
                       object_type="actor", object_ref=actor_ref, outcome=AuditOutcome.ALLOWED)
    return enabled


def set_email_notices(actor_ref: str, enabled: bool) -> bool:
    """The login turns emails about its own care on or off. Needs a bound tenant; audited."""
    with transaction.atomic():
        ctx = require_context()
        EmailPreference.objects.update_or_create(
            actor_ref=actor_ref, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
            defaults={"enabled": enabled})
        record(actor_ref=actor_ref, action="comms.email_notices_on" if enabled
               else "comms.email_notices_off", object_type="actor", object_ref=actor_ref,
               outcome=AuditOutcome.ALLOWED)
        if not enabled:                                # TC37: nothing already queued goes out
            address = trust.login_email_of_actor(actor_ref)
            if address and (cancel_queued(kind="patient_update", to_address=address)
                            + cancel_queued(kind="appointment_update", to_address=address)):
                record(actor_ref=actor_ref, action="comms.queued_emails_cancelled",
                       object_type="actor", object_ref=actor_ref, outcome=AuditOutcome.ALLOWED)
    return enabled


# ------------------------------------------------------------------ the weekly summary (DEV-392)
def weekly_report_enabled(organization_ref: str) -> bool:
    """Does this clinic get the weekly summary email? Off unless its administrator turned it on."""
    return ReportSchedule.objects.filter(
        organization_ref=organization_ref, weekly=True, **_scope()).exists()


def set_weekly_report(organization_ref: str, enabled: Any, *, by: str) -> bool:
    """Turn the clinic's weekly summary email on or off. Choosing the same thing again is
    harmless. Returns what is now in force."""
    if not isinstance(enabled, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["weekly_report"])
    with transaction.atomic():
        row, _ = ReportSchedule.objects.select_for_update().get_or_create(
            organization_ref=organization_ref, defaults={"weekly": enabled}, **_scope())
        if row.weekly != enabled:
            row.weekly = enabled
            row.entity_version += 1
            row.save(update_fields=["weekly", "entity_version", "updated_at"])
        record(actor_ref=by, action="comms.set_weekly_report", object_type="report_schedule",
               object_ref=row.public_id, outcome=AuditOutcome.ALLOWED,
               reason_code="on" if enabled else "off")
    return enabled
