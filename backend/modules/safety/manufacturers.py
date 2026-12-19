"""The register of legal manufacturers (GHE-08 AT05, DEV-703).

A regulated capability may be approved only when its statement names a legal manufacturer that is
on this register and still active. Only a safety officer adds a name or retires one. The name is
free text that the safety officer has checked against the manufacturer's own record outside the
product: the register is the list of names that have been checked, not a connection to any
national register. Retiring a name does not touch statements already approved; it stops new ones.
"""
from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.api import AuditOutcome, record

from .models import LegalManufacturer, ManufacturerStatus

MAX_NAMES = 200


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _clean(name: object) -> str:
    text = " ".join(name.split()) if isinstance(name, str) else ""
    if not 2 <= len(text) <= 120 or any(ord(ch) < 32 for ch in text):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["name"])
    return text


def manufacturer_dict(m: LegalManufacturer) -> dict[str, Any]:
    return {"public_id": m.public_id, "name": m.name, "status": m.status,
            "added_by_ref": m.added_by_ref, "created_at": m.created_at.isoformat()}


def list_all() -> list[dict[str, Any]]:
    rows = LegalManufacturer.objects.filter(**_scope()).order_by("status", "name")
    return [manufacturer_dict(m) for m in rows]


def is_registered(name: str) -> bool:
    """Whether this name (case and spacing ignored) is an active entry on the register."""
    key = " ".join(name.split()).casefold() if isinstance(name, str) else ""
    return bool(key) and LegalManufacturer.objects.filter(
        key=key, status=ManufacturerStatus.ACTIVE, **_scope()).exists()


def add(name: object, *, actor_ref: str) -> dict[str, Any]:
    text = _clean(name)
    with transaction.atomic():
        if LegalManufacturer.objects.filter(**_scope()).count() >= MAX_NAMES:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["name"])
        try:
            with transaction.atomic():
                row = LegalManufacturer.objects.create(
                    name=text, key=text.casefold(), added_by_ref=actor_ref, **_scope())
        except IntegrityError:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None      # already registered
        record(actor_ref=actor_ref, action="safety.manufacturer_added",
               object_type="manufacturer", object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
        return manufacturer_dict(row)


def retire(ref: str, *, actor_ref: str) -> dict[str, Any]:
    with transaction.atomic():
        row = LegalManufacturer.objects.select_for_update().filter(
            public_id=ref, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.status != ManufacturerStatus.ACTIVE:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.status = ManufacturerStatus.RETIRED
        row.entity_version += 1
        row.save(update_fields=["status", "entity_version", "updated_at"])
        record(actor_ref=actor_ref, action="safety.manufacturer_retired",
               object_type="manufacturer", object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
        return manufacturer_dict(row)
