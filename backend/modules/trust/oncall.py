"""Who is on call for an incident, and what happens when nobody answers (GHE-18 G-01, G-10;
DEV-202).

A serious incident (SEV-0, SEV-1, of unknown severity, or touching patient safety) gets an OWNER and
a DEPUTY from Zoiko's support and safety staff: by name, or from the shift running on the on-call
rota. The owner acknowledges it. If nobody has acknowledged it within ACK_WITHIN, the worker
escalates it to the deputy once. If the deputy does not answer within ACK_WITHIN either, or nobody
is named at all, it is raised to everyone who can be on call, once (DEV-590). Each escalation is a
timeline entry, a short e-mail with no incident details, and a page. Every step of an incident is
written to its timeline, which is never changed. Closing a SEV-0 or SEV-1 incident needs the
restoration notice: what customers and partners were told (G-10).
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Q

from foundation.cell_context import require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.mail import queue_email
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .email_flows import verified_login_email_of_actor
from .models import (
    Actor,
    Incident,
    IncidentEvent,
    IncidentSeverity,
    IncidentStatus,
    OnCallShift,
    RoleAssignment,
    Status,
)
from .services import context_for, list_tenants

ACK_WITHIN = dt.timedelta(minutes=15)
# GHE-08 AT38 (DEV-495): an incident of unknown severity must be evaluated by a clinician within
# this time, or every safety officer is told and the on-call person is paged, once.
ASSESS_WITHIN = dt.timedelta(hours=4)
ESCALATE_EVERY_SECONDS = 60.0
ON_CALL_ROLES = ("R11", "R12")
SERIOUS = (IncidentSeverity.SEV0, IncidentSeverity.SEV1, IncidentSeverity.UNKNOWN)
LONGEST_SHIFT = dt.timedelta(days=31)


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def log_event(incident: Incident, kind: str, actor_ref: str, note: str = "") -> None:
    IncidentEvent.objects.create(incident=incident, kind=kind, actor_ref=actor_ref,
                                 note=note[:300], **_scope())


def staff_choices() -> list[str]:
    """Public ids of this (platform) tenant's active logins that hold a support or safety role."""
    rows = RoleAssignment.objects.filter(
        role__role_code__in=ON_CALL_ROLES, status=Status.ACTIVE,
        actor__status=Status.ACTIVE, **_scope()).values_list("actor__public_id", flat=True)
    return sorted(set(rows))


def _own(incident_ref: str) -> Incident:
    row = Incident.objects.select_for_update().filter(public_id=incident_ref, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row


def _name(row: Incident, owner_ref: str, deputy_ref: str, actor_ref: str, now: dt.datetime,
          note: str = "") -> None:
    row.owner_ref, row.deputy_ref, row.assigned_at = owner_ref, deputy_ref, now
    row.acknowledged_at, row.acknowledged_by_ref = None, ""
    row.escalated_at, row.all_paged_at = None, None
    row.co_acknowledged_at, row.co_acknowledged_by_ref = None, ""
    row.entity_version += 1
    row.save(update_fields=["owner_ref", "deputy_ref", "assigned_at", "acknowledged_at",
                            "acknowledged_by_ref", "escalated_at", "all_paged_at",
                            "co_acknowledged_at", "co_acknowledged_by_ref",
                            "entity_version", "updated_at"])
    log_event(row, "assigned", actor_ref, note)
    record(actor_ref=actor_ref, action="incident.assign", object_type="incident",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)


# ------------------------------------------------------------------ the rota (DEV-590)
def current_shift(clock: Clock | None = None) -> OnCallShift | None:
    now = utc_now(clock)
    return (OnCallShift.objects.filter(
        ended_at__isnull=True, starts_at__lte=now, ends_at__gt=now, **_scope())
        .order_by("-created_at").first())


def _on_shift(clock: Clock | None = None) -> list[str]:
    """The running shift's people who can still be on call, owner first."""
    shift = current_shift(clock)
    if shift is None:
        return []
    staff = set(staff_choices())
    return [ref for ref in (shift.owner_ref, shift.deputy_ref) if ref in staff]


def needs_cover(row: Incident) -> bool:
    return row.status == IncidentStatus.OPEN and (row.severity in SERIOUS or row.safety_impact)


def cover(row: Incident, clock: Clock | None = None) -> bool:
    """Name whoever is on call on a serious incident that has nobody. Returns True if it did."""
    if row.owner_ref or not needs_cover(row):
        return False
    people = _on_shift(clock)
    if not people:
        return False
    deputy = people[1] if len(people) > 1 else ""
    _name(row, people[0], deputy, "system", utc_now(clock), "From the on-call rota")
    return True


def _moment(value: object, field: str) -> dt.datetime:
    try:
        moment = dt.datetime.fromisoformat(str(value))
    except ValueError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field]) from None
    if moment.tzinfo is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])
    return moment


def shift_dict(row: OnCallShift) -> dict[str, Any]:
    return {"public_id": row.public_id, "owner_ref": row.owner_ref,
            "deputy_ref": row.deputy_ref, "starts_at": row.starts_at.isoformat(),
            "ends_at": row.ends_at.isoformat()}


def add_shift(*, owner_ref: str, deputy_ref: str, starts_at: object, ends_at: object,
              actor_ref: str, clock: Clock | None = None) -> dict[str, Any]:
    """Put an owner and a different deputy on call for a time. Shifts never overlap. Serious
    incidents nobody was named for go to them as soon as the shift is running."""
    choices = set(staff_choices())
    if owner_ref not in choices:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["owner"])
    if deputy_ref not in choices or deputy_ref == owner_ref:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["deputy"])
    now = utc_now(clock)
    start = max(_moment(starts_at, "starts_at"), now) if starts_at else now
    end = _moment(ends_at, "ends_at")
    if end <= start or end - start > LONGEST_SHIFT:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["ends_at"])
    with transaction.atomic():
        if OnCallShift.objects.filter(
                ended_at__isnull=True, starts_at__lt=end, ends_at__gt=start, **_scope()).exists():
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        shift = OnCallShift.objects.create(
            owner_ref=owner_ref, deputy_ref=deputy_ref, starts_at=start, ends_at=end,
            set_by_ref=actor_ref, **_scope())
        record(actor_ref=actor_ref, action="on_call.shift_add", object_type="on_call_shift",
               object_ref=shift.public_id, outcome=AuditOutcome.ALLOWED)
        for row in Incident.objects.select_for_update().filter(
                status=IncidentStatus.OPEN, owner_ref="", **_scope()):
            cover(row, clock)
        return shift_dict(shift)


def end_shift(*, shift_ref: str, actor_ref: str, clock: Clock | None = None) -> dict[str, Any]:
    """End a shift now, or take a future one off the rota. Incidents already named stay named."""
    now = utc_now(clock)
    with transaction.atomic():
        shift = OnCallShift.objects.select_for_update().filter(
            public_id=shift_ref, **_scope()).first()
        if shift is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if shift.ended_at is not None or shift.ends_at <= now:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        shift.ended_at = now
        shift.entity_version += 1
        shift.save(update_fields=["ended_at", "entity_version", "updated_at"])
        record(actor_ref=actor_ref, action="on_call.shift_end", object_type="on_call_shift",
               object_ref=shift.public_id, outcome=AuditOutcome.ALLOWED)
        return shift_dict(shift)


def rota(clock: Clock | None = None) -> dict[str, Any]:
    """The running and coming shifts, and whether anybody is on call at this moment."""
    rows = OnCallShift.objects.filter(
        ended_at__isnull=True, ends_at__gt=utc_now(clock), **_scope()).order_by("starts_at")
    return {"shifts": [shift_dict(r) for r in rows], "covered_now": bool(_on_shift(clock))}


def assign(*, incident_ref: str, owner_ref: str, deputy_ref: str, actor_ref: str) -> Incident:
    """Name the owner and the deputy (two different support or safety staff). Re-assigning starts
    the acknowledgement clock again."""
    choices = set(staff_choices())
    if owner_ref not in choices:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["owner"])
    if deputy_ref not in choices or deputy_ref == owner_ref:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["deputy"])
    with transaction.atomic():
        row = _own(incident_ref)
        if row.status != IncidentStatus.OPEN:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if row.security and row.safety_impact:        # G-06 (DEV-470): both owners engaged
            pair = (_roles(owner_ref), _roles(deputy_ref))
            if not (("R11" in pair[0] and "R12" in pair[1])
                    or ("R12" in pair[0] and "R11" in pair[1])):
                raise ZoikoError(ErrorCode.VALIDATION_FAILED,
                                 fields=["security_and_clinical_owner"])
        _name(row, owner_ref, deputy_ref, actor_ref, utc_now())
        return row


def _roles(actor_ref: str) -> set[str]:
    return set(RoleAssignment.objects.filter(
        actor__public_id=actor_ref, status=Status.ACTIVE, **_scope())
        .values_list("role__role_code", flat=True))


def acknowledge(*, incident_ref: str, actor_ref: str, clock: Clock | None = None) -> Incident:
    """The owner or the deputy says "I have it". Once; on a joint security and safety incident
    (G-06) each of the two says it, the second as the co-acknowledgement."""
    with transaction.atomic():
        row = _own(incident_ref)
        if actor_ref not in (row.owner_ref, row.deputy_ref) or not row.owner_ref:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        joint = row.security and row.safety_impact
        if (joint and row.status == IncidentStatus.OPEN and row.acknowledged_at is not None
                and row.co_acknowledged_at is None and actor_ref != row.acknowledged_by_ref):
            row.co_acknowledged_at, row.co_acknowledged_by_ref = utc_now(clock), actor_ref
            row.entity_version += 1
            row.save(update_fields=["co_acknowledged_at", "co_acknowledged_by_ref",
                                    "entity_version", "updated_at"])
            log_event(row, "co_acknowledged", actor_ref)
            record(actor_ref=actor_ref, action="incident.co_acknowledge", object_type="incident",
                   object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
            return row
        if row.status != IncidentStatus.OPEN or row.acknowledged_at is not None:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.acknowledged_at, row.acknowledged_by_ref = utc_now(clock), actor_ref
        row.entity_version += 1
        row.save(update_fields=["acknowledged_at", "acknowledged_by_ref", "entity_version",
                                "updated_at"])
        log_event(row, "acknowledged", actor_ref)
        record(actor_ref=actor_ref, action="incident.acknowledge", object_type="incident",
               object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
        return row


def timeline(incident_ref: str) -> list[dict[str, Any]]:
    row = Incident.objects.filter(public_id=incident_ref, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return [{"kind": e.kind, "actor_ref": e.actor_ref, "note": e.note,
             "at": e.created_at.isoformat()}
            for e in IncidentEvent.objects.filter(incident=row, **_scope()).order_by("created_at")]


def _tell(row: Incident, kind: str, addresses: list[str], key: str, summary: str) -> None:
    """A short e-mail with no incident details, and a page (DEV-400: a reference, never a title)."""
    from foundation import paging

    for ref in addresses:
        address = verified_login_email_of_actor(ref) if ref else None
        if address:
            queue_email(kind=kind, to_address=address, values={
                "app_url": str(getattr(settings, "PLATFORM_APP_URL", ""))})
    paging.trigger(f"zoiko-{settings.ZOIKO_CELL_ID}-incident-{row.public_id}{key}", summary,
                   severity="critical", runbook="docs/runbooks/README.md")


def _mark(row: Incident, field: str, now: dt.datetime, kind: str, note: str) -> None:
    setattr(row, field, now)
    row.entity_version += 1
    row.save(update_fields=[field, "entity_version", "updated_at"])
    log_event(row, kind, "system", note)


def _to_everyone(row: Incident, now: dt.datetime, why: str) -> None:
    _mark(row, "all_paged_at", now, "escalated_all", why)
    _tell(row, "incident_unattended", staff_choices(), "-all",
          "A serious incident has nobody answering for it")


def escalate_due(clock: Clock | None = None) -> int:
    """One step, once each, for every serious open incident nobody has acknowledged: name whoever
    is on call, then the deputy, then everyone. Bound to the platform tenant. Returns how many were
    escalated."""
    now = utc_now(clock)
    late = now - ACK_WITHIN
    done = 0
    with transaction.atomic():
        due = Incident.objects.select_for_update(skip_locked=True).filter(
            Q(severity__in=SERIOUS) | Q(safety_impact=True),
            status=IncidentStatus.OPEN, acknowledged_at__isnull=True, all_paged_at__isnull=True,
            **_scope())
        for row in due:
            if not row.owner_ref:
                if not cover(row, clock) and row.created_at <= late:
                    _to_everyone(row, now, "Nobody is named for it")
                    done += 1
            elif row.escalated_at is None:
                if row.assigned_at is None or row.assigned_at > late:
                    continue
                if row.deputy_ref:
                    _mark(row, "escalated_at", now, "escalated",
                          "Not acknowledged in time: sent to the deputy")
                    _tell(row, "incident_escalation", [row.deputy_ref], "",
                          "A serious incident was not acknowledged in time")
                else:
                    _to_everyone(row, now, "Not acknowledged in time, and there is no deputy")
                done += 1
            elif row.escalated_at <= late:
                _to_everyone(row, now, "The deputy did not acknowledge it either")
                done += 1
    return done


def assessment_overdue(clock: Clock | None = None) -> int:
    """Flag, once, every open incident whose severity is still unknown after ASSESS_WITHIN: a
    timeline entry, an email to every safety officer with a verified address, and a page. It stays
    open and unknown until a clinician evaluates it. Bound to the platform tenant."""
    now = utc_now(clock)
    done = 0
    with transaction.atomic():
        due = list(Incident.objects.select_for_update(skip_locked=True).filter(
            status=IncidentStatus.OPEN, severity=IncidentSeverity.UNKNOWN,
            assessment_overdue_at__isnull=True, created_at__lte=now - ASSESS_WITHIN, **_scope()))
        if not due:
            return 0
        officers = RoleAssignment.objects.filter(
            role__role_code="R12", status=Status.ACTIVE, actor__status=Status.ACTIVE, **_scope()
        ).values_list("actor__public_id", flat=True)
        addresses = sorted({a for a in (verified_login_email_of_actor(o) for o in officers) if a})
        from foundation import paging

        for row in due:
            row.assessment_overdue_at = now
            row.entity_version += 1
            row.save(update_fields=["assessment_overdue_at", "entity_version", "updated_at"])
            log_event(row, "assess_overdue", "system",
                      "Severity still unknown: waiting for a clinician's evaluation")
            for address in addresses:
                queue_email(kind="incident_escalation", to_address=address, values={
                    "app_url": str(getattr(settings, "PLATFORM_APP_URL", ""))})
            paging.trigger(f"zoiko-{settings.ZOIKO_CELL_ID}-assess-{row.public_id}",
                           "An incident's severity was not evaluated in time",
                           severity="critical", runbook="docs/runbooks/README.md")
            done += 1
    return done


def escalate_all() -> int:
    """For the worker: every active platform tenant in turn."""
    total = 0
    for tenant in list_tenants():
        if tenant["type"] == "platform" and tenant["status"] == "active":
            with tenant_transaction(context_for(tenant["public_id"])):
                total += escalate_due()
                total += assessment_overdue()
    return total


__all__ = ["Actor", "acknowledge", "add_shift", "assessment_overdue", "assign", "cover",
           "end_shift", "escalate_all", "escalate_due", "log_event", "rota", "staff_choices",
           "timeline"]
