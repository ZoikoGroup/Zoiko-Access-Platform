"""The platform's incident log: a hand-written record of what went wrong and how it ended.

A record only: it raises no alarm and fixes nothing. It must never hold patient details; the
screen says so, but the words are free text and cannot be checked here.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.db.models import Q

from foundation.cell_context import require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy

from .models import Incident, IncidentSeverity, IncidentStatus
from .oncall import cover, log_event
from .releases import _clean

MAX_LIST = 200
FOLLOW_UP_WITHIN = dt.timedelta(days=30)


def _reporting() -> Any:
    """safety_reporting imports this module, so it is fetched when used (DEV-452)."""
    from . import safety_reporting

    return safety_reporting


def is_joint(row: Incident) -> bool:
    """A security incident that also touches patient safety (G-06, DEV-470)."""
    return bool(row.security and row.safety_impact)


def incident_dict(row: Incident) -> dict[str, Any]:
    return {
        "public_id": row.public_id, "title": row.title, "severity": row.severity,
        "happened_on": row.happened_on.isoformat(), "details": row.details,
        "status": row.status, "resolution": row.resolution,
        "resolved_on": row.resolved_on.isoformat() if row.resolved_on else None,
        "recorded_by_ref": row.recorded_by_ref, "resolved_by_ref": row.resolved_by_ref,
        "assessed_by_ref": row.assessed_by_ref, "assessment_note": row.assessment_note,
        "safety_impact": row.safety_impact, "handoff_note": row.handoff_note,
        "handoff_by_ref": row.handoff_by_ref, "handoff_evidence": row.handoff_evidence,
        "handoff_checked_by_ref": row.handoff_checked_by_ref,
        "handoff_checked_at": (
            row.handoff_checked_at.isoformat() if row.handoff_checked_at else None),
        "all_paged_at": row.all_paged_at.isoformat() if row.all_paged_at else None,
        "owner_ref": row.owner_ref, "deputy_ref": row.deputy_ref,
        "assigned_at": row.assigned_at.isoformat() if row.assigned_at else None,
        "acknowledged_at": row.acknowledged_at.isoformat() if row.acknowledged_at else None,
        "acknowledged_by_ref": row.acknowledged_by_ref,
        "escalated_at": row.escalated_at.isoformat() if row.escalated_at else None,
        "restoration_notice": row.restoration_notice,
        "country": row.country,
        "report_due_at": row.report_due_at.isoformat() if row.report_due_at else None,
        "reported_at": row.reported_at.isoformat() if row.reported_at else None,
        "reported_by_ref": row.reported_by_ref, "report_number": row.report_number,
        "report_overdue": row.report_overdue_at is not None and row.reported_at is None,
        "partner_ref": row.partner_ref,
        "security": row.security, "joint": is_joint(row),
        "co_acknowledged_at": row.co_acknowledged_at.isoformat()
        if row.co_acknowledged_at else None,
        "co_acknowledged_by_ref": row.co_acknowledged_by_ref,
        "followup_due_on": row.followup_due_on.isoformat() if row.followup_due_on else None,
        "followup_at": row.followup_at.isoformat() if row.followup_at else None,
        "followup_by_ref": row.followup_by_ref, "followup_note": row.followup_note,
        "created_at": row.created_at.isoformat(),
    }


def add_incident(
    *,
    title: object,
    severity: object,
    happened_on: object,
    details: object = "",
    safety_impact: object = False,
    country: object = "",
    security: object = False,
    actor_public_id: str,
    decision: policy.Decision,
    organization_public_id: str | None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Record one incident (starts open). The date may be today or earlier, with one day of slack
    for time zones. Needs the right to write the platform."""
    policy.check_receipt(
        decision, actor_public_id=actor_public_id, operation="write:platform",
        organization_public_id=organization_public_id, subject_ref=None,
    )
    clean_title = _clean(title, "title", 120, required=True)
    clean_details = _clean(details, "details", 2000, required=False, multiline=True)
    if severity not in IncidentSeverity.values:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["severity"])
    if not isinstance(safety_impact, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["safety_impact"])
    if not isinstance(security, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["security"])
    if not isinstance(happened_on, dt.date) or isinstance(happened_on, dt.datetime):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["happened_on"])
    if happened_on > utc_now(clock).date() + dt.timedelta(days=1):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["happened_on"])
    row = Incident.objects.create(
        title=clean_title, severity=severity, happened_on=happened_on, details=clean_details,
        safety_impact=safety_impact, recorded_by_ref=actor_public_id, security=security,
        country=_reporting()._country(country, required=False))
    _reporting()._refresh_due(row)
    log_event(row, "recorded", actor_public_id)
    record(actor_ref=actor_public_id, action="incident.record", object_type="incident",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
    cover(row, clock)       # DEV-590: a serious one goes to whoever is on call
    return incident_dict(row)


def record_system_incident(
    *,
    title: object,
    details: object = "",
    safety_impact: bool = True,
    clock: Clock | None = None,
    partner_ref: str = "",
) -> dict[str, Any]:
    """Open an unassessed safety incident automatically (e.g. confirmed wrong-patient result,
    DEV-385). Needs the platform tenant bound. Stays open until a safety officer assesses it."""
    clean_title = _clean(title, "title", 120, required=True)
    clean_details = _clean(details, "details", 2000, required=False, multiline=True)
    row = Incident.objects.create(
        title=clean_title,
        severity=IncidentSeverity.UNKNOWN,
        happened_on=utc_now(clock).date(),
        details=clean_details,
        safety_impact=safety_impact,
        recorded_by_ref="system",
        partner_ref=partner_ref[:22],
    )
    log_event(row, "recorded", "system")
    record(
        actor_ref="system",
        action="incident.record",
        object_type="incident",
        object_ref=row.public_id,
        outcome=AuditOutcome.ALLOWED,
    )
    cover(row, clock)
    return incident_dict(row)


def get_incident(incident_ref: str) -> dict[str, Any]:
    ctx = require_context()
    row = Incident.objects.filter(
        public_id=incident_ref, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return incident_dict(row)


def resolve_incident(
    *,
    incident_ref: str,
    resolution: object,
    actor_public_id: str,
    decision: policy.Decision,
    organization_public_id: str | None,
    restoration_notice: object = "",
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Close an open incident with a note on how it ended. It can be closed once; the closing
    date is the server's today, not typed by the person. A SEV-0 or SEV-1 incident also needs the
    restoration notice: what customers and partners were told (G-10, DEV-202)."""
    policy.check_receipt(
        decision, actor_public_id=actor_public_id, operation="write:platform",
        organization_public_id=organization_public_id, subject_ref=None,
    )
    note = _clean(resolution, "resolution", 1000, required=True, multiline=True)
    ctx = require_context()
    row = Incident.objects.select_for_update().filter(
        public_id=incident_ref, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if row.status != IncidentStatus.OPEN:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    if row.severity == IncidentSeverity.UNKNOWN:      # AT38: stays open until it is evaluated
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["severity"])
    if row.safety_impact and not row.handoff_note:    # G-08: not while a safety item is unresolved
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["handoff"])
    if is_joint(row):                                 # G-06 (DEV-470)
        if row.co_acknowledged_at is None:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["both_owners"])
        if row.handoff_by_ref == actor_public_id:
            raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["clinical_veto"])
    blocked = _reporting().report_blocks_closing(row)              # AT37, AT40 (DEV-452)
    if blocked:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[blocked])
    if row.safety_impact and row.handoff_checked_at is None:       # DEV-590: and it was checked
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["handoff_check"])
    notice = _clean(restoration_notice, "restoration_notice", 1000, required=False,
                    multiline=True)
    if row.severity in (IncidentSeverity.SEV0, IncidentSeverity.SEV1) and len(notice) < 10:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["restoration_notice"])
    row.restoration_notice = notice
    row.status, row.resolution = IncidentStatus.RESOLVED, note
    row.resolved_on, row.resolved_by_ref = utc_now(clock).date(), actor_public_id
    if row.safety_impact or row.severity in (IncidentSeverity.SEV0, IncidentSeverity.SEV1):
        row.followup_due_on = row.resolved_on + FOLLOW_UP_WITHIN              # AT54
    row.entity_version += 1
    row.save(update_fields=[
        "status", "resolution", "resolved_on", "resolved_by_ref", "restoration_notice",
        "followup_due_on", "entity_version", "updated_at"])
    log_event(row, "resolved", actor_public_id)
    record(actor_ref=actor_public_id, action="incident.resolve", object_type="incident",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
    return incident_dict(row)


def record_handoff(
    *, incident_ref: str, note: object, evidence: object, actor_public_id: str,
) -> dict[str, Any]:
    """A safety officer records the hand-off or fallback that covers an incident with a safety
    impact (G-08, DEV-191), and what shows it is in place (DEV-590). Only for an open incident
    flagged as touching safety, once until a check refuses it. The caller has already checked the
    person is a safety officer."""
    clean = _clean(note, "note", 300, required=True)
    if len(clean) < 3:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    shown = _clean(evidence, "evidence", 300, required=True)
    if len(shown) < 3:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["evidence"])
    ctx = require_context()
    row = Incident.objects.select_for_update().filter(
        public_id=incident_ref, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if row.status != IncidentStatus.OPEN or not row.safety_impact or row.handoff_note:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    row.handoff_note, row.handoff_by_ref, row.handoff_evidence = clean, actor_public_id, shown
    row.entity_version += 1
    row.save(update_fields=["handoff_note", "handoff_by_ref", "handoff_evidence",
                            "entity_version", "updated_at"])
    log_event(row, "handoff", actor_public_id)
    record(actor_ref=actor_public_id, action="incident.handoff", object_type="incident",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
    return incident_dict(row)


def _open_incident(incident_ref: str) -> Incident:
    ctx = require_context()
    row = Incident.objects.select_for_update().filter(
        public_id=incident_ref, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if row.status != IncidentStatus.OPEN:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    return row


def check_handoff(
    *, incident_ref: str, in_place: object, note: object, actor_public_id: str,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """A second person says whether the recorded hand-off really is in place (G-08, DEV-590). If it
    is not, it is taken off (the timeline keeps it) and has to be recorded again. The caller has
    already checked the person is support or safety staff."""
    if not isinstance(in_place, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["in_place"])
    found = _clean(note, "note", 300, required=True)
    if len(found) < 3:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    row = _open_incident(incident_ref)
    if not row.handoff_note:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    if row.handoff_by_ref == actor_public_id:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if row.handoff_checked_at is not None:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    if in_place:
        row.handoff_checked_by_ref, row.handoff_checked_at = actor_public_id, utc_now(clock)
    else:
        row.handoff_note, row.handoff_by_ref, row.handoff_evidence = "", "", ""
    row.entity_version += 1
    row.save(update_fields=["handoff_note", "handoff_by_ref", "handoff_evidence",
                            "handoff_checked_by_ref", "handoff_checked_at", "entity_version",
                            "updated_at"])
    log_event(row, "handoff_checked" if in_place else "handoff_refused", actor_public_id, found)
    record(actor_ref=actor_public_id, action="incident.handoff_check", object_type="incident",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
    return incident_dict(row)


def flag_safety(
    *, incident_ref: str, actor_public_id: str, clock: Clock | None = None,
) -> dict[str, Any]:
    """Mark an open incident as touching patient safety after it was logged (DEV-590). It can only
    be added, never taken away. The caller has already checked the person is support or safety
    staff."""
    row = _open_incident(incident_ref)
    if row.safety_impact:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    row.safety_impact = True
    row.entity_version += 1
    row.save(update_fields=["safety_impact", "entity_version", "updated_at"])
    log_event(row, "safety_flagged", actor_public_id)
    record(actor_ref=actor_public_id, action="incident.safety_flag", object_type="incident",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
    cover(row, clock)
    return incident_dict(row)


def assess_incident(
    *, incident_ref: str, severity: object, note: object, actor_public_id: str,
) -> dict[str, Any]:
    """A safety officer gives an incident of unknown severity its level, with a note on what was
    evaluated (AT38). Only an open incident that is still unassessed; the caller has already
    checked the person is a safety officer. Nothing else about the entry changes."""
    if severity not in IncidentSeverity.values or severity == IncidentSeverity.UNKNOWN:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["severity"])
    clean = _clean(note, "note", 300, required=True)
    if len(clean) < 3:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    ctx = require_context()
    row = Incident.objects.select_for_update().filter(
        public_id=incident_ref, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if row.status != IncidentStatus.OPEN or row.severity != IncidentSeverity.UNKNOWN:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    row.severity, row.assessed_by_ref, row.assessment_note = severity, actor_public_id, clean
    row.entity_version += 1
    row.save(update_fields=[
        "severity", "assessed_by_ref", "assessment_note", "entity_version", "updated_at"])
    _reporting()._refresh_due(row)                    # AT37: the limit may depend on severity
    log_event(row, "assessed", actor_public_id, f"severity {severity}")
    record(actor_ref=actor_public_id, action="incident.assess", object_type="incident",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED, details={"severity": severity})
    return incident_dict(row)


SERIOUS = (IncidentSeverity.SEV0, IncidentSeverity.SEV1, IncidentSeverity.UNKNOWN)


def serious_incident_summary(clock: Clock | None = None) -> dict[str, int]:
    """Open incidents that should hold a release back (DEV-183): SEV-0, SEV-1, and any whose
    severity nobody has assessed yet (an unknown level counts as serious until a safety officer
    says otherwise, AT38). Counts only. Needs a bound tenant (the platform's)."""
    ctx = require_context()
    open_rows = Incident.objects.filter(
        status=IncidentStatus.OPEN, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)
    return {"open": open_rows.count(),
            "serious": open_rows.filter(
                Q(severity__in=SERIOUS) | Q(safety_impact=True)).count(),
            "unassessed": open_rows.filter(severity=IncidentSeverity.UNKNOWN).count(),
            "followups_overdue": Incident.objects.filter(
                followup_due_on__lt=utc_now(clock).date(), followup_at__isnull=True,
                cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).count()}


def list_incidents(limit: int = 100) -> list[dict[str, Any]]:
    """Open incidents first, then the newest date, then the newest entry. The caller has
    authorized `read:platform`."""
    ctx = require_context()
    rows = list(Incident.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id))
    rows.sort(key=lambda r: (r.status != IncidentStatus.OPEN, -r.happened_on.toordinal(),
                             -r.created_at.timestamp()))
    return [incident_dict(r) for r in rows[: max(1, min(limit, MAX_LIST))]]


def open_platform_incident(
    *,
    title: str,
    details: str = "",
    safety_impact: bool = False,
    clock: Clock | None = None,
    partner_ref: str = "",
) -> dict[str, Any] | None:
    """Open an unassessed platform incident once while an open incident with the same title
    already stands. No-ops safely if no active platform tenant exists."""
    from .services import context_for, list_tenants

    plat = next(
        (t for t in list_tenants() if t["type"] == "platform" and t["status"] == "active"),
        None,
    )
    if plat is None:
        return None
    clean_title = _clean(title, "title", 120, required=True)
    with tenant_transaction(context_for(plat["public_id"])):
        ctx = require_context()
        already = Incident.objects.filter(
            title=clean_title, status=IncidentStatus.OPEN,
            cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
        ).first()
        if already is not None:
            return None
        return record_system_incident(
            title=clean_title, details=details, safety_impact=safety_impact, clock=clock,
            partner_ref=partner_ref,
        )
