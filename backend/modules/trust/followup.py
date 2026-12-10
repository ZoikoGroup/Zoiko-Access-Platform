"""The follow-up owed once a safety or serious incident is closed (GHE-08 AT54, DEV-593).

Lives in Zoiko's platform space: bind the platform tenant.
"""
from __future__ import annotations

from typing import Any

from django.db import transaction

from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .incidents import incident_dict
from .models import Incident, IncidentStatus
from .oncall import _scope, log_event
from .releases import _clean


def record_followup(*, incident_ref: str, note: object, actor_ref: str,
                    clock: Clock | None = None) -> dict[str, Any]:
    """What was found after the incident was closed. The caller has checked a safety officer."""
    words = _clean(note, "note", 500, required=True)
    if len(words) < 10:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    with transaction.atomic():
        row = Incident.objects.select_for_update().filter(
            public_id=incident_ref, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if (row.status != IncidentStatus.RESOLVED or row.followup_due_on is None
                or row.followup_at is not None):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.followup_note, row.followup_by_ref = words, actor_ref
        row.followup_at = utc_now(clock)
        row.entity_version += 1
        row.save(update_fields=["followup_note", "followup_by_ref", "followup_at",
                                "entity_version", "updated_at"])
        log_event(row, "followup_done", actor_ref)
        record(actor_ref=actor_ref, action="incident.followup_done", object_type="incident",
               object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
    return incident_dict(row)
