"""The clinical-handoff escalation protocol (GHE-18 E-10, DEV-741).

A handoff nobody has accepted is escalated to the clinic's administrator once it has waited as
long as the safety officers have approved. The wait is theirs to choose, so it is written down,
reviewed by a second officer and kept with its history: it is never edited, only replaced. With no
approved protocol nothing here escalates (the older rule, a result handoff's own 24 hours, stands).
"""
from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .models import EscalationProtocol, ProtocolStatus

MIN_HOURS, MAX_HOURS = 1, 24     # past a handoff's own 24-hour answer window nothing is left to do


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def protocol_dict(p: EscalationProtocol) -> dict[str, Any]:
    return {"id": p.public_id, "revision": p.revision, "wait_hours": p.wait_hours,
            "basis": p.basis, "status": p.status, "proposed_by": p.proposed_by_ref,
            "decided_by": p.decided_by_ref, "note": p.note,
            "decided_at": p.decided_at.isoformat() if p.decided_at else None,
            "created_at": p.created_at.isoformat()}


def list_protocols() -> list[dict[str, Any]]:
    return [protocol_dict(p) for p in
            EscalationProtocol.objects.filter(**_scope()).order_by("-revision")[:50]]


def current_wait_hours() -> tuple[int, int] | None:
    """(hours, revision) of the protocol in force, or None. Call with the platform tenant bound."""
    p = EscalationProtocol.objects.filter(status=ProtocolStatus.APPROVED, **_scope()).first()
    return (p.wait_hours, p.revision) if p else None


def propose(*, wait_hours: Any, basis: Any, actor_ref: str) -> dict[str, Any]:
    if type(wait_hours) is not int or not MIN_HOURS <= wait_hours <= MAX_HOURS:
        raise _bad("wait_hours")
    words = " ".join(basis.split()) if isinstance(basis, str) else ""
    if not 10 <= len(words) <= 300 or any(ord(ch) < 32 for ch in words):
        raise _bad("basis")
    with transaction.atomic():
        last = EscalationProtocol.objects.filter(**_scope()).order_by("-revision").first()
        try:
            with transaction.atomic():
                p = EscalationProtocol.objects.create(
                    revision=(last.revision + 1) if last else 1, wait_hours=wait_hours,
                    basis=words, proposed_by_ref=actor_ref, **_scope())
        except IntegrityError:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None   # one is already waiting
        record(actor_ref=actor_ref, action="safety.escalation_proposed",
               object_type="escalation_protocol", object_ref=p.public_id,
               outcome=AuditOutcome.ALLOWED, details={"wait_hours": wait_hours})
        return protocol_dict(p)


def _waiting(ref: str, actor_ref: str) -> EscalationProtocol:
    p = EscalationProtocol.objects.select_for_update().filter(public_id=ref, **_scope()).first()
    if p is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if p.status != ProtocolStatus.PROPOSED:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    if p.proposed_by_ref == actor_ref:       # never your own
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["decided_by"])
    return p


def approve(ref: str, *, actor_ref: str, clock: Clock | None = None) -> dict[str, Any]:
    with transaction.atomic():
        p = _waiting(ref, actor_ref)
        EscalationProtocol.objects.filter(status=ProtocolStatus.APPROVED, **_scope()).update(
            status=ProtocolStatus.SUPERSEDED)
        p.status, p.decided_by_ref = ProtocolStatus.APPROVED, actor_ref
        p.decided_at = utc_now(clock)
        p.entity_version += 1
        p.save(update_fields=["status", "decided_by_ref", "decided_at", "entity_version",
                              "updated_at"])
        record(actor_ref=actor_ref, action="safety.escalation_approved",
               object_type="escalation_protocol", object_ref=p.public_id,
               outcome=AuditOutcome.ALLOWED, details={"wait_hours": p.wait_hours})
        return protocol_dict(p)


def reject(ref: str, *, reason: Any, actor_ref: str, clock: Clock | None = None
           ) -> dict[str, Any]:
    words = " ".join(reason.split()) if isinstance(reason, str) else ""
    if not 3 <= len(words) <= 200:
        raise _bad("reason")
    with transaction.atomic():
        p = _waiting(ref, actor_ref)
        p.status, p.decided_by_ref = ProtocolStatus.REJECTED, actor_ref
        p.decided_at = utc_now(clock)
        p.note = words
        p.entity_version += 1
        p.save(update_fields=["status", "decided_by_ref", "decided_at", "note",
                              "entity_version", "updated_at"])
        record(actor_ref=actor_ref, action="safety.escalation_rejected",
               object_type="escalation_protocol", object_ref=p.public_id,
               outcome=AuditOutcome.ALLOWED)
        return protocol_dict(p)
