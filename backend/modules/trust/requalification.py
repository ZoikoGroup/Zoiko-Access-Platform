"""Requalifications and the post-market follow-up they start (GHE-08 AT54, DEV-866).

When something safety-relevant is qualified again after a change or an incident, that is recorded
here, in Zoiko's platform space next to the incident log:

  * a partner integration's certification: recorded by itself when a new version (or a new way of
    authenticating) of a partner that was live before is put live again (T-48, DEV-859), or by a
    safety officer by hand, for example after an incident;
  * a country pack: recorded by a safety officer when a pack was checked again.

A PASSED requalification starts the same post-market follow-up as a closed safety incident
(DEV-484): due FOLLOW_UP_DAYS later, recorded once by a safety officer, audited, and a late one
holds every release at "no go". A FAILED one starts nothing and clears nothing: no follow-up is
closed, no certification or pack changes, and it holds every release until the same thing passes
a later requalification.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .incidents import FOLLOW_UP_DAYS, followup_note, followup_overdue, write_followup
from .models import Incident, Requalification, RequalificationKind, RequalificationOutcome
from .releases import _clean

TRIGGERS = ("change", "incident")
MAX_LIST = 200


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def requalification_dict(row: Requalification) -> dict[str, Any]:
    return {
        "public_id": row.public_id, "subject_kind": row.subject_kind, "subject": row.subject,
        "subject_version": row.subject_version, "outcome": row.outcome, "trigger": row.trigger,
        "incident_ref": row.incident_ref, "note": row.note,
        "recorded_by_ref": row.recorded_by_ref, "created_at": row.created_at.isoformat(),
        "followup_due_on": row.followup_due_on.isoformat() if row.followup_due_on else None,
        "followup_note": row.followup_note, "followup_by_ref": row.followup_by_ref,
        "followup_at": row.followup_at.isoformat() if row.followup_at else None,
        "followup_overdue": followup_overdue(row, utc_now().date()),
        # A failed one stands until the same subject passes a later requalification.
        "standing_failure": row.outcome == RequalificationOutcome.FAILED
        and _latest(row.subject_kind, row.subject) == row.pk,
    }


def _latest(kind: str, subject: str) -> Any:
    found = Requalification.objects.filter(
        subject_kind=kind, subject=subject, **_scope()).order_by("-created_at", "-id").first()
    return found.pk if found else None


def record_requalification(
    *,
    subject_kind: object,
    subject: object,
    outcome: object,
    trigger: object,
    note: object,
    actor_public_id: str,
    subject_version: object = "",
    incident_ref: object = "",
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Record one requalification. The caller has checked who may record it (a safety officer
    by hand; the go-live step for a partner recertified) and that the subject exists. A trigger
    of "incident" names the platform incident that led to it."""
    if subject_kind not in RequalificationKind.values:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subject_kind"])
    if outcome not in RequalificationOutcome.values:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["outcome"])
    if trigger not in TRIGGERS:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["trigger"])
    clean_subject = _clean(subject, "subject", 64, required=True)
    version = _clean(subject_version, "subject_version", 40, required=False)
    clean_note = followup_note(note)        # what was checked: the same rule as a follow-up
    linked = _clean(incident_ref, "incident", 22, required=False)
    if trigger == "incident" and not linked:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["incident"])
    if linked and not Incident.objects.filter(public_id=linked, **_scope()).exists():
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["incident"])
    passed = outcome == RequalificationOutcome.PASSED
    row = Requalification.objects.create(
        subject_kind=subject_kind, subject=clean_subject, subject_version=version,
        outcome=outcome, trigger=trigger, incident_ref=linked, note=clean_note,
        recorded_by_ref=actor_public_id,
        followup_due_on=(utc_now(clock).date() + dt.timedelta(days=FOLLOW_UP_DAYS))
        if passed else None,
        **_scope())
    record(actor_ref=actor_public_id, action="requalification.record",
           object_type="requalification", object_ref=row.public_id,
           outcome=AuditOutcome.ALLOWED, reason_code=row.outcome,
           details={"subject_kind": row.subject_kind, "trigger": row.trigger})
    return requalification_dict(row)


def record_requalification_followup(
    *, requalification_ref: str, note: object, actor_public_id: str, clock: Clock | None = None,
) -> dict[str, Any]:
    """A safety officer records the post-market follow-up of a passed requalification: what was
    checked once the requalified thing had been in use. Once, and only when one is due (never for
    a failed one). The caller has already checked the person is a safety officer."""
    clean = followup_note(note)
    row = Requalification.objects.select_for_update().filter(
        public_id=requalification_ref, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    write_followup(row, clean, actor_public_id, clock)
    record(actor_ref=actor_public_id, action="requalification.followup",
           object_type="requalification", object_ref=row.public_id,
           outcome=AuditOutcome.ALLOWED)
    return requalification_dict(row)


def list_requalifications(limit: int = 100) -> list[dict[str, Any]]:
    """The newest first. The caller has authorized reading the platform."""
    rows = Requalification.objects.filter(**_scope()).order_by("-created_at", "-id")
    return [requalification_dict(r) for r in rows[: max(1, min(limit, MAX_LIST))]]


def failed_requalifications() -> int:
    """How many subjects' latest requalification failed: each holds releases at "no go" until
    the same subject passes a later one."""
    latest: dict[tuple[str, str], str] = {}
    for kind, subject, outcome in Requalification.objects.filter(**_scope()).order_by(
            "created_at", "id").values_list("subject_kind", "subject", "outcome"):
        latest[(kind, subject)] = outcome
    return sum(1 for o in latest.values() if o == RequalificationOutcome.FAILED)
