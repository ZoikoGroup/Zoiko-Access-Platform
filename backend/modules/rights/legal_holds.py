"""A clinic's own legal hold on a patient's records (GHE-16 TC54, DEV-437).

A hold on a data request (DEV-192) only exists when the patient asked for something. A clinic can
also be under a legal duty to keep someone's records with no request at all: a claim, an
investigation, a regulator's request. This records that duty on the patient. While it stands, a
retention batch leaves every record of theirs alone (it is a hold source for `foundation.retention`)
and no erasure request of theirs can be completed. It is lifted with a reason; the row stays.
"""
from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .models import LegalHold

MIN_WORDS, MAX_WORDS = 3, 300


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _words(value: object, field: str) -> str:
    if not isinstance(value, str) or not MIN_WORDS <= len(value.strip()) <= MAX_WORDS:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])
    return value.strip()


def hold_dict(h: LegalHold) -> dict[str, Any]:
    return {"id": h.public_id, "person_ref": h.person_ref, "reason": h.reason,
            "set_by_ref": h.set_by_ref, "placed_at": h.created_at.isoformat(),
            "ended_at": h.ended_at.isoformat() if h.ended_at else None,
            "ended_by_ref": h.ended_by_ref, "end_note": h.end_note}


def standing(person_ref: str) -> LegalHold | None:
    return LegalHold.objects.filter(person_ref=person_ref, ended_at__isnull=True,
                                    **_scope()).first()


def holds_of(person_ref: str) -> list[dict[str, Any]]:
    """Every hold this patient has had, newest first."""
    rows = LegalHold.objects.filter(person_ref=person_ref, **_scope()).order_by("-created_at")
    return [hold_dict(h) for h in rows]


def persons_held() -> frozenset[str]:
    """For `foundation.retention`: every patient with a standing clinic hold."""
    return frozenset(LegalHold.objects.filter(ended_at__isnull=True, **_scope())
                     .values_list("person_ref", flat=True))


def place(*, person_ref: str, organization_ref: str, reason: object, by: str) -> dict[str, Any]:
    """Place a hold with a reason (at least a few words). One standing hold per patient."""
    words = _words(reason, "reason")
    try:
        with transaction.atomic():
            h = LegalHold.objects.create(person_ref=person_ref, organization_ref=organization_ref,
                                         reason=words, set_by_ref=by)
    except IntegrityError:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["hold"]) from None   # already held
    record(actor_ref=by, action="rights.legal_hold_placed", object_type="legal_hold",
           object_ref=h.public_id, outcome=AuditOutcome.ALLOWED)
    return hold_dict(h)


def lift(*, person_ref: str, note: object, by: str, clock: Clock | None = None) -> dict[str, Any]:
    """Lift the standing hold, with a reason (the duty has ended). From then on the patient's
    records follow the clinic's retention rules and requests again."""
    words = _words(note, "note")
    with transaction.atomic():
        h = LegalHold.objects.select_for_update().filter(
            person_ref=person_ref, ended_at__isnull=True, **_scope()).first()
        if h is None:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["hold"])   # nothing standing
        h.ended_at, h.ended_by_ref, h.end_note = utc_now(clock), by, words
        h.entity_version += 1
        h.save(update_fields=["ended_at", "ended_by_ref", "end_note", "entity_version",
                              "updated_at"])
        record(actor_ref=by, action="rights.legal_hold_lifted", object_type="legal_hold",
               object_ref=h.public_id, outcome=AuditOutcome.ALLOWED)
    return hold_dict(h)
