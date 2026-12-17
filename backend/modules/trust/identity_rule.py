"""The customer's rule: patients see their clinical records only once their identity is checked
(GHE-06 AT-01, DEV-671; lead decision 16 December 2026).

A confirmed email proves an address, not a person. When the customer's administrator turns this
on (`Tenant.records_need_identity`), a patient whose own identity has not been checked by clinic
staff against an official document (identity_proof.py) sees their notes, attachments, results,
prescriptions and care plans as held, with a request to ask the clinic for a check. Booking,
messages, the account and consents are not affected.

- Only the patient's OWN record is held. A guardian reads a child's record under a grant that
  staff approved after checking the guardian's proof (family.py), so the child's record is not.
- Staff and clinicians are never affected.
- Off unless turned on, so patients already using the app see no change until their clinic
  chooses. A check that lapses (expired, withdrawn, details changed) holds the records again.
"""
from __future__ import annotations

from typing import Any

from django.db import transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.api import AuditOutcome, record

from .models import IdentityStatus, Person, Status, Tenant


def _tenant() -> Tenant:
    ctx = require_context()
    return Tenant.objects.get(id=ctx.tenant_id, cell_id=ctx.cell_id)


def required() -> bool:
    return bool(_tenant().records_need_identity)


def unverified_own(actor_public_id: str, person_refs: list[str]) -> set[str]:
    """Which of these records belong to this login's own person and are not yet checked, while
    the rule is on. Empty when it is off."""
    if not person_refs or not required():
        return set()
    ctx = require_context()
    return set(Person.objects.filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, public_id__in=list(person_refs),
        linked_actor__public_id=actor_public_id,
    ).exclude(identity_status=IdentityStatus.VERIFIED).values_list("public_id", flat=True))


def set_requirement(enabled: object, *, by: str) -> bool:
    """The customer's administrator turns the rule on or off. Audited."""
    if not isinstance(enabled, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["required"])
    ctx = require_context()
    with transaction.atomic():
        Tenant.objects.filter(id=ctx.tenant_id, cell_id=ctx.cell_id).update(
            records_need_identity=enabled)
        record(actor_ref=by, action="tenant.records_identity", object_type="tenant",
               object_ref=str(ctx.tenant_id)[:36], outcome=AuditOutcome.ALLOWED,
               reason_code="required" if enabled else "not_required")
    return enabled


def status() -> dict[str, Any]:
    """The rule, and how many patients with a login have not been checked (for the screen)."""
    ctx = require_context()
    unchecked = Person.objects.filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, status=Status.ACTIVE,
        linked_actor__isnull=False,
    ).exclude(identity_status=IdentityStatus.VERIFIED).count()
    return {"required": required(), "patients_unchecked": unchecked}
