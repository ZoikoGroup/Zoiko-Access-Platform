"""Reporting an incident to a regulator in time, and telling the clinics it affects (DEV-452).

GHE-06 AT37: the time limit for reporting an adverse event differs by country, so it is set per
country and severity (ReportingLimit) by a safety officer. Nothing is preset: the limits are the
law's, and guessing them would be worse than having none. An incident names the country whose
regulator must hear of it; its deadline counts from when Zoiko recorded it. Past the deadline and
still unreported, it is flagged once and the on-call person is paged. It cannot be closed while a
report is due and not made.

GHE-06 AT40: a notice to an affected clinic, which the clinic's administrator must acknowledge. It
is kept in both tenants under one reference, written in one database transaction, and an incident
cannot be closed while any of its notices waits for an acknowledgment.

Never patient details: titles, severities and messages written by Zoiko staff.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from django.conf import settings
from django.db import transaction

from foundation.cell_context import require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.ids import new_public_id
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .incidents import incident_dict
from .models import (
    Incident,
    IncidentNotice,
    IncidentSeverity,
    IncidentStatus,
    ReportingLimit,
    TenantType,
)
from .oncall import log_event
from .releases import _clean

COUNTRY = re.compile(r"^[A-Z]{2}$")
MAX_HOURS = 24 * 366
CHECK_EVERY_SECONDS = 15 * 60
SENT, RECEIVED = "sent", "received"


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _country(value: object, *, required: bool) -> str:
    if value in (None, "") and not required:
        return ""
    text = value.strip().upper() if isinstance(value, str) else ""
    if not COUNTRY.match(text):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["country"])
    return text


def _incident(incident_ref: str, *, lock: bool = False) -> Incident:
    rows = Incident.objects.select_for_update() if lock else Incident.objects
    row = rows.filter(public_id=incident_ref, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row


# --- AT37: time limits ----------------------------------------------------------------------

def limit_dict(row: ReportingLimit) -> dict[str, Any]:
    return {"country": row.country, "severity": row.severity, "hours": row.hours,
            "set_by_ref": row.set_by_ref, "updated_at": row.updated_at.isoformat()}


def list_reporting_limits() -> list[dict[str, Any]]:
    """Every time limit in force in this (platform) tenant, by country then severity."""
    return [limit_dict(r) for r in
            ReportingLimit.objects.filter(hours__gt=0, **_scope()).order_by("country", "severity")]


def set_reporting_limit(
    *, country: object, severity: object, hours: object, actor_public_id: str,
) -> dict[str, Any]:
    """Set (or change) one country's limit for one severity. `hours` of 0 removes it. Open
    incidents for that country and severity that are not yet reported get the new deadline. The
    caller has checked the person is a safety officer."""
    code = _country(country, required=True)
    if severity not in IncidentSeverity.values:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["severity"])
    if not isinstance(hours, int) or isinstance(hours, bool) or not 0 <= hours <= MAX_HOURS:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["hours"])
    scope = _scope()
    # A removed limit is kept with 0 hours: the app's database login never deletes rows.
    row, _ = ReportingLimit.objects.update_or_create(
        country=code, severity=severity, **scope,
        defaults={"hours": hours, "set_by_ref": actor_public_id})
    made = limit_dict(row) if hours else None
    for incident in Incident.objects.select_for_update().filter(
            country=code, severity=severity, status=IncidentStatus.OPEN,
            reported_at__isnull=True, **scope):
        _refresh_due(incident)
    record(actor_ref=actor_public_id, action="incident.reporting_limit", object_type="incident",
           object_ref=f"{code}-{severity}", outcome=AuditOutcome.ALLOWED,
           details={"country": code, "severity": severity, "hours": hours})
    return {"limit": made}


def _refresh_due(row: Incident) -> None:
    """Work out the deadline again from the country, severity and the limits set now."""
    due = None
    if row.country:
        limit = ReportingLimit.objects.filter(
            country=row.country, severity=row.severity, hours__gt=0, **_scope()).first()
        if limit is not None:
            due = row.created_at + dt.timedelta(hours=limit.hours)
    if due != row.report_due_at:
        row.report_due_at = due
        row.report_overdue_at = None
        row.entity_version += 1
        row.save(update_fields=[
            "report_due_at", "report_overdue_at", "entity_version", "updated_at"])


def refresh_due_of(incident_ref: str) -> None:
    """After an incident's severity changed (AT38 assessment)."""
    row = _incident(incident_ref, lock=True)
    if row.reported_at is None:
        _refresh_due(row)


def set_incident_country(
    *, incident_ref: str, country: object, actor_public_id: str,
) -> dict[str, Any]:
    """Name the country whose regulator must hear of an open, unreported incident (or clear it
    with an empty value). The caller has checked the person is a safety officer."""
    code = _country(country, required=False)
    row = _incident(incident_ref, lock=True)
    if row.status != IncidentStatus.OPEN or row.reported_at is not None:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    row.country = code
    row.entity_version += 1
    row.save(update_fields=["country", "entity_version", "updated_at"])
    _refresh_due(row)
    log_event(row, "country", actor_public_id, code or "cleared")
    record(actor_ref=actor_public_id, action="incident.country", object_type="incident",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED, details={"country": code})
    return incident_dict(row)


def mark_reported(
    *, incident_ref: str, report_number: object, actor_public_id: str,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Record that the regulator was told, with the number it gave (or a short note). Once, and
    only for an incident that names a country. The time is the server's."""
    number = _clean(report_number, "report_number", 120, required=True)
    row = _incident(incident_ref, lock=True)
    if not row.country:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["country"])
    if row.reported_at is not None:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    now = utc_now(clock)
    row.reported_at, row.reported_by_ref, row.report_number = now, actor_public_id, number
    row.entity_version += 1
    row.save(update_fields=[
        "reported_at", "reported_by_ref", "report_number", "entity_version", "updated_at"])
    late = row.report_due_at is not None and now > row.report_due_at
    log_event(row, "reported", actor_public_id, "late" if late else "")
    record(actor_ref=actor_public_id, action="incident.reported", object_type="incident",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED,
           details={"country": row.country, "late": late})
    return incident_dict(row)


def flag_overdue(clock: Clock | None = None) -> int:
    """Flag, once, each incident past its reporting deadline and not reported, and page the
    on-call person. Bound to the platform tenant. Returns how many were flagged."""
    now = utc_now(clock)
    done = 0
    with transaction.atomic():
        for row in Incident.objects.select_for_update(skip_locked=True).filter(
                report_due_at__lt=now, reported_at__isnull=True,
                report_overdue_at__isnull=True, **_scope()):
            row.report_overdue_at = now
            row.entity_version += 1
            row.save(update_fields=["report_overdue_at", "entity_version", "updated_at"])
            log_event(row, "report_overdue", "system",
                      f"Not reported to the {row.country} regulator in time")
            from foundation import paging

            paging.trigger(f"zoiko-{settings.ZOIKO_CELL_ID}-report-{row.public_id}",
                           "An incident was not reported to a regulator in time",
                           severity="critical", runbook="docs/runbooks/README.md")
            done += 1
    return done


def flag_overdue_all() -> int:
    """For the worker: every active platform tenant in turn."""
    from .services import context_for, list_tenants

    total = 0
    for tenant in list_tenants():
        if tenant["type"] == "platform" and tenant["status"] == "active":
            with tenant_transaction(context_for(tenant["public_id"])):
                total += flag_overdue()
    return total


def report_blocks_closing(row: Incident) -> str | None:
    """Why an incident cannot be closed yet, for resolve_incident: a report due and not made
    (AT37), or a notice a clinic has not acknowledged (AT40)."""
    if row.report_due_at is not None and row.reported_at is None:
        return "report"
    if IncidentNotice.objects.filter(incident_ref=row.public_id, side=SENT,
                                     acknowledged_at__isnull=True, **_scope()).exists():
        return "notices"
    return None


# --- AT40: notices to affected clinics ------------------------------------------------------

def notice_dict(row: IncidentNotice, names: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "public_id": row.notice_ref, "incident_ref": row.incident_ref,
        "clinic_tenant_ref": row.clinic_tenant_ref,
        "clinic": (names or {}).get(row.clinic_tenant_ref, ""),
        "title": row.title, "severity": row.severity, "message": row.message,
        "recorded_by_ref": row.recorded_by_ref, "sent_at": row.created_at.isoformat(),
        "acknowledged_at": row.acknowledged_at.isoformat() if row.acknowledged_at else None,
        "acknowledged_by_ref": row.acknowledged_by_ref,
        "acknowledgment_note": row.acknowledgment_note,
    }


def _clinic_names() -> dict[str, str]:
    from .services import list_tenants

    return {t["public_id"]: t["name"] for t in list_tenants()}


def send_notice(
    *, incident_ref: str, clinic_tenant_ref: object, message: object, actor_public_id: str,
) -> dict[str, Any]:
    """Tell one affected clinic about an open incident. Bound to the platform tenant; the clinic's
    copy is written in its own tenant in the same database transaction. Once per clinic and
    incident while one is waiting for an acknowledgment."""
    from .services import context_for, list_tenants

    text = _clean(message, "message", 1000, required=True, multiline=True)
    if len(text) < 10:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["message"])
    clinic = next((t for t in list_tenants() if t["public_id"] == clinic_tenant_ref), None)
    if clinic is None or clinic["type"] != TenantType.PROVIDER_ORG or clinic["status"] != "active":
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["clinic"])
    row = _incident(incident_ref, lock=True)
    if row.status != IncidentStatus.OPEN:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    if IncidentNotice.objects.filter(
            incident_ref=row.public_id, clinic_tenant_ref=clinic["public_id"], side=SENT,
            acknowledged_at__isnull=True, **_scope()).exists():
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    shared = {"notice_ref": new_public_id(), "incident_ref": row.public_id,
              "clinic_tenant_ref": clinic["public_id"], "title": row.title,
              "severity": row.severity, "message": text, "recorded_by_ref": actor_public_id}
    sent = IncidentNotice.objects.create(side=SENT, **shared, **_scope())
    with tenant_transaction(context_for(clinic["public_id"])):
        IncidentNotice.objects.create(side=RECEIVED, **shared, **_scope())
        record(actor_ref=actor_public_id, action="incident.notice_received",
               object_type="incident_notice", object_ref=sent.notice_ref,
               outcome=AuditOutcome.ALLOWED)
    log_event(row, "notice_sent", actor_public_id, clinic["name"][:200])
    record(actor_ref=actor_public_id, action="incident.notice_sent", object_type="incident",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED,
           details={"notice": sent.notice_ref})
    return notice_dict(sent, {clinic["public_id"]: clinic["name"]})


def list_sent_notices(incident_ref: str) -> list[dict[str, Any]]:
    """The notices sent about one incident, newest first (platform tenant)."""
    _incident(incident_ref)
    names = _clinic_names()
    return [notice_dict(r, names) for r in IncidentNotice.objects.filter(
        incident_ref=incident_ref, side=SENT, **_scope()).order_by("-created_at")]


def list_received_notices() -> list[dict[str, Any]]:
    """The notices this clinic received: waiting for an acknowledgment first, then newest."""
    rows = list(IncidentNotice.objects.filter(side=RECEIVED, **_scope()))
    rows.sort(key=lambda r: (r.acknowledged_at is not None, -r.created_at.timestamp()))
    return [notice_dict(r) for r in rows]


def acknowledge_notice(
    *, notice_ref: str, note: object, actor_public_id: str, clock: Clock | None = None,
) -> dict[str, Any]:
    """The clinic's administrator acknowledges a notice, once, with an optional note. Bound to the
    clinic's tenant; the platform's copy and the incident's timeline are updated in the same
    database transaction."""
    from .services import context_for, list_tenants

    clean = _clean(note if note is not None else "", "note", 300, required=False)
    row = IncidentNotice.objects.select_for_update().filter(
        notice_ref=notice_ref, side=RECEIVED, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if row.acknowledged_at is not None:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    now = utc_now(clock)
    row.acknowledged_at, row.acknowledged_by_ref = now, actor_public_id
    row.acknowledgment_note = clean
    row.entity_version += 1
    row.save(update_fields=["acknowledged_at", "acknowledged_by_ref", "acknowledgment_note",
                            "entity_version", "updated_at"])
    record(actor_ref=actor_public_id, action="incident.notice_acknowledged",
           object_type="incident_notice", object_ref=row.notice_ref,
           outcome=AuditOutcome.ALLOWED)
    for tenant in list_tenants():
        if tenant["type"] != "platform" or tenant["status"] != "active":
            continue
        with tenant_transaction(context_for(tenant["public_id"])):
            sent = IncidentNotice.objects.select_for_update().filter(
                notice_ref=notice_ref, side=SENT, **_scope()).first()
            if sent is None:
                continue
            sent.acknowledged_at, sent.acknowledged_by_ref = now, actor_public_id
            sent.acknowledgment_note = clean
            sent.entity_version += 1
            sent.save(update_fields=["acknowledged_at", "acknowledged_by_ref",
                                     "acknowledgment_note", "entity_version", "updated_at"])
            incident = Incident.objects.filter(public_id=sent.incident_ref, **_scope()).first()
            if incident is not None:
                log_event(incident, "notice_answered", actor_public_id, clean)
    return notice_dict(row)


__all__ = [
    "CHECK_EVERY_SECONDS", "acknowledge_notice", "flag_overdue", "flag_overdue_all",
    "list_received_notices", "list_reporting_limits", "list_sent_notices", "mark_reported",
    "refresh_due_of", "report_blocks_closing", "send_notice", "set_incident_country",
    "set_reporting_limit",
]
