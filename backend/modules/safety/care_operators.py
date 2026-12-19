"""The register of care operators (GHE-08 AT06, DEV-707).

Some capabilities are used only with a care operator: the clinical service that takes responsibility
for the patients who use them. A statement marked "needs a care operator" can be approved only when
the operator it names is on this register and still active. Only a safety officer adds a name or
retires one. The name is free text that the safety officer has checked against the operator's own
record outside the product: the register is the list of names that have been checked, not a
connection to any national register. Retiring a name does not touch statements already approved; it
stops new ones.
"""
from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.api import AuditOutcome, record

from .models import CareOperator, OperatorStatus

MAX_NAMES = 200


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _clean(name: object) -> str:
    text = " ".join(name.split()) if isinstance(name, str) else ""
    if not 2 <= len(text) <= 120 or any(ord(ch) < 32 for ch in text):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["name"])
    return text


def operator_dict(m: CareOperator) -> dict[str, Any]:
    return {"public_id": m.public_id, "name": m.name, "status": m.status,
            "added_by_ref": m.added_by_ref, "created_at": m.created_at.isoformat()}


def list_all() -> list[dict[str, Any]]:
    rows = CareOperator.objects.filter(**_scope()).order_by("status", "name")
    return [operator_dict(m) for m in rows]


def is_registered(name: str) -> bool:
    """Whether this name (case and spacing ignored) is an active entry on the register."""
    key = " ".join(name.split()).casefold() if isinstance(name, str) else ""
    return bool(key) and CareOperator.objects.filter(
        key=key, status=OperatorStatus.ACTIVE, **_scope()).exists()


def add(name: object, *, actor_ref: str) -> dict[str, Any]:
    text = _clean(name)
    with transaction.atomic():
        if CareOperator.objects.filter(**_scope()).count() >= MAX_NAMES:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["name"])
        try:
            with transaction.atomic():
                row = CareOperator.objects.create(
                    name=text, key=text.casefold(), added_by_ref=actor_ref, **_scope())
        except IntegrityError:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None      # already registered
        record(actor_ref=actor_ref, action="safety.care_operator_added",
               object_type="care_operator", object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
        return operator_dict(row)


def retire(ref: str, *, actor_ref: str) -> dict[str, Any]:
    with transaction.atomic():
        row = CareOperator.objects.select_for_update().filter(
            public_id=ref, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.status != OperatorStatus.ACTIVE:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.status = OperatorStatus.RETIRED
        row.entity_version += 1
        row.save(update_fields=["status", "entity_version", "updated_at"])
        record(actor_ref=actor_ref, action="safety.care_operator_retired",
               object_type="care_operator", object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
        return operator_dict(row)
