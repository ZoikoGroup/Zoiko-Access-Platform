"""Coded condition flags on a patient, and the codes a capability is not approved for (GHE-08 AT07,
DEV-786).

Condition data otherwise lives only in encrypted clinical notes, which the server must never read
to decide anything. So a treating clinician sets a flag from a SHORT FIXED LIST of broad
categories. A flag is a code and nothing else: no text, no date, no value. The approved statement
of a capability may list codes it is not approved for; a patient with an active flag for one of
them is refused that capability, with the same answer as any other policy refusal (so the answer
does not say which condition). A patient with no flag is not refused: the rule is only as good as
what clinicians record, and the statement says so.

Setting or clearing needs an allowed `attest:diagnostic` decision for exactly this clinician and
patient (a doctor with a care relationship). Rows are never deleted. Every change is audited.
"""
from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy
from modules.trust import api as trust

from .models import FlagStatus, PatientCondition

OPERATION = "attest:diagnostic"

# Broad categories, not diagnoses. Adding one is a code change that the safety lead reviews.
CONDITIONS: dict[str, str] = {
    "pregnancy": "Pregnancy",
    "immunocompromised": "Weakened immune system",
    "cardiac": "Heart condition",
    "diabetes": "Diabetes",
    "epilepsy": "Epilepsy or seizures",
    "renal_impairment": "Kidney impairment",
    "cognitive_impairment": "Cognitive impairment",
}


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def clean_codes(value: object, field: str = "excluded_conditions") -> list[str]:
    """A list of known codes for a statement, sorted, without repeats."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) and v in CONDITIONS
                                              for v in value):
        raise _bad(field)
    return sorted(set(value))


def flag_dict(row: PatientCondition) -> dict[str, Any]:
    return {"id": row.public_id, "person": row.person_ref, "organization": row.organization_ref,
            "code": row.code, "label": CONDITIONS.get(row.code, row.code), "status": row.status,
            "set_by": row.set_by_ref, "set_at": row.created_at.isoformat(),
            "cleared_by": row.cleared_by_ref or None,
            "cleared_at": row.cleared_at.isoformat() if row.cleared_at else None}


def list_for_person(person_ref: str, *, only_active: bool = False) -> list[dict[str, Any]]:
    rows = PatientCondition.objects.filter(person_ref=person_ref, **_scope()).order_by("created_at")
    if only_active:
        rows = rows.filter(status=FlagStatus.ACTIVE)
    return [flag_dict(r) for r in rows]


def active_codes(person_ref: str) -> frozenset[str]:
    """The codes flagged on a patient now. Needs a bound customer."""
    return frozenset(PatientCondition.objects.filter(
        person_ref=person_ref, status=FlagStatus.ACTIVE, **_scope()).values_list("code", flat=True))


def set_flag(*, person_ref: str, organization_ref: str, code: object, by: str,
             decision: policy.Decision, clock: Clock | None = None) -> dict[str, Any]:
    policy.check_receipt(decision, actor_public_id=by, operation=OPERATION,
                         organization_public_id=organization_ref, subject_ref=person_ref)
    if not isinstance(code, str) or code not in CONDITIONS:
        raise _bad("code")
    if not trust.credentials_allow(by, organization_ref, clock):
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["credentials"])
    row = PatientCondition(person_ref=person_ref, organization_ref=organization_ref, code=code,
                           set_by_ref=by, **_scope())
    try:
        with transaction.atomic():
            row.save()
    except IntegrityError:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None       # already flagged, and active
    record(actor_ref=by, action="safety.condition_set", object_type="patient_condition",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED, reason_code=code)
    return flag_dict(row)


def get(flag_ref: str) -> dict[str, Any]:
    """Which patient and clinic a flag belongs to, so the caller can ask the policy engine."""
    found = PatientCondition.objects.filter(public_id=flag_ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return {"id": found.public_id, "person": found.person_ref,
            "organization": found.organization_ref, "status": found.status}


def clear_flag(*, flag_ref: str, by: str, decision: policy.Decision,
               clock: Clock | None = None) -> dict[str, Any]:
    row = PatientCondition.objects.select_for_update().filter(
        public_id=flag_ref, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    policy.check_receipt(decision, actor_public_id=by, operation=OPERATION,
                         organization_public_id=row.organization_ref, subject_ref=row.person_ref)
    if row.status != FlagStatus.ACTIVE:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    row.status = FlagStatus.CLEARED
    row.cleared_by_ref = by
    row.cleared_at = utc_now(clock)
    row.save()
    record(actor_ref=by, action="safety.condition_cleared", object_type="patient_condition",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED, reason_code=row.code)
    return flag_dict(row)
