"""Evidence that no longer matches its recorded hash (GHE-15 D-06, DEV-745).

D-06: "Critical evidence hash differs after restore -> Case/record marked integrity exception."
Every stored file (a note's, a claim's, a lab report) keeps the SHA-256 of what was uploaded.
After a restore, each module re-reads its files and compares (`check_attachment_hashes`); one whose
hash differs, or that can no longer be read, is marked here, and opening it is refused until a
person has looked. Nothing is repaired or deleted. Only the kind, the record and the reason are
kept, never the content.
"""
from __future__ import annotations

from collections.abc import Iterable

from django.db import IntegrityError, transaction

from foundation.cell_context import require_context

from .audit import record
from .models import AuditOutcome, IntegrityException

REASONS = ("hash_differs", "unreadable")


def flag(kind: str, object_ref: str, reason: str) -> bool:
    """Mark one record of the bound customer. True when it was newly marked."""
    ctx = require_context()
    try:
        with transaction.atomic():
            IntegrityException.objects.create(
                kind=kind, object_ref=object_ref, reason=reason,
                cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)
    except IntegrityError:
        return False
    record(actor_ref="system", action="evidence.integrity_exception", object_type=kind,
           object_ref=object_ref, outcome=AuditOutcome.FAILED, reason_code=reason)
    return True


def is_flagged(kind: str, object_ref: str) -> bool:
    ctx = require_context()
    return IntegrityException.objects.filter(
        kind=kind, object_ref=object_ref, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).exists()


def open_count() -> int:
    ctx = require_context()
    return IntegrityException.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).count()


def listing() -> Iterable[dict[str, str]]:
    ctx = require_context()
    for row in IntegrityException.objects.filter(
            cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).order_by("created_at"):
        yield {"kind": row.kind, "record": row.object_ref, "reason": row.reason,
               "found_at": row.created_at.isoformat()}
