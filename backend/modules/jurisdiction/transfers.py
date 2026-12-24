"""Moving patient data from one country to another needs both countries' approval (GHE-04 AT-23,
DEV-751).

Until now no patient data left the UK (DEV-418: `ZOIKO_DATA_COUNTRIES`). An exception is a
CORRIDOR: from one country to another, for one purpose, that the SOURCE jurisdiction and the
RECEIVING jurisdiction each approved on their own:

    requested (support, R11) --source approval (safety officer, R12)-->
        --receiving approval (a different safety officer)--> approved
    requested | approved --revoke / refuse (either side, with a reason)--> revoked / refused

Three different people stand behind an approved corridor: whoever asked, and one approver for each
side. Nothing counts until both sides are in, and a revoked or refused corridor counts for nothing.
`authorized(source, receiving, purpose)` is what a flow asks before sending data across a border.
Rows live in Zoiko's platform space, like country packs.

TEMPORARY (please confirm): safety officers stand in for each country's own regulator or legal
reviewer, as they do for country packs (DEV-128). Who really approves for a country is open.
"""
from __future__ import annotations

import re
from typing import Any

from django.db import IntegrityError, transaction

from foundation import control_plane
from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy

from .models import CorridorState, TransferCorridor

PURPOSES = ("partner_webhooks", "care_referral", "results_sharing", "support_access",
            "disaster_recovery")
SIDES = ("source", "receiving")
_COUNTRY = re.compile(r"^[A-Z]{2}$")
MAX_NOTE = 300


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def corridor_dict(c: TransferCorridor) -> dict[str, Any]:
    def at(value: Any) -> str | None:
        return value.isoformat() if value else None
    return {
        "public_id": c.public_id, "source_country": c.source_country,
        "receiving_country": c.receiving_country, "purpose": c.purpose, "state": c.state,
        "requested_by": c.requested_by_ref, "reason": c.reason,
        "source_approved_by": c.source_approved_by_ref or None,
        "source_approved_at": at(c.source_approved_at),
        "receiving_approved_by": c.receiving_approved_by_ref or None,
        "receiving_approved_at": at(c.receiving_approved_at),
        "created_at": c.created_at.isoformat(),
    }


def _check(decision: policy.Decision, actor: str, operation: str, org: str | None,
           roles: frozenset[str]) -> None:
    policy.check_receipt(decision, actor_public_id=actor, operation=operation,
                         organization_public_id=org)
    if decision.role_code not in roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)


def _audit(actor: str, action: str, row: TransferCorridor) -> None:
    record(actor_ref=actor, action=f"jurisdiction.corridor_{action}",
           object_type="transfer_corridor", object_ref=row.public_id,
           outcome=AuditOutcome.ALLOWED, reason_code=row.state)


def _note(value: Any, field: str = "reason") -> str:
    words = " ".join(value.split()) if isinstance(value, str) else ""
    if not 3 <= len(words) <= MAX_NOTE or any(ord(ch) < 32 for ch in words):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])
    return words


def request(*, source: Any, receiving: Any, purpose: Any, reason: Any, actor_public_id: str,
            decision: policy.Decision, organization_ref: str | None) -> dict[str, Any]:
    """Support asks for a corridor. The countries must differ, each a two-letter code."""
    _check(decision, actor_public_id, "write:platform", organization_ref, frozenset({"R11"}))
    src = source.strip().upper() if isinstance(source, str) else ""
    dst = receiving.strip().upper() if isinstance(receiving, str) else ""
    if not _COUNTRY.match(src) or not _COUNTRY.match(dst) or src == dst:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["countries"])
    if purpose not in PURPOSES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["purpose"])
    why = _note(reason)
    try:
        with transaction.atomic():
            row = TransferCorridor.objects.create(
                source_country=src, receiving_country=dst, purpose=purpose, reason=why,
                requested_by_ref=actor_public_id, **_scope())
    except IntegrityError:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None    # already asked or approved
    _audit(actor_public_id, "requested", row)
    return corridor_dict(row)


def approve(*, corridor_ref: str, side: Any, actor_public_id: str, decision: policy.Decision,
            organization_ref: str | None, clock: Clock | None = None) -> dict[str, Any]:
    """One country's approval. A safety officer who neither asked nor approved the other side."""
    if side not in SIDES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["side"])
    _check(decision, actor_public_id, "attest:platform", organization_ref, frozenset({"R12"}))
    control_plane.refuse_if_lost("transfer_approval")
    with transaction.atomic():
        row = _own(corridor_ref)
        if row.state != CorridorState.REQUESTED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        mine, other = (("source", "receiving") if side == "source" else ("receiving", "source"))
        if getattr(row, f"{mine}_approved_by_ref"):
            return corridor_dict(row)                           # repeating it is harmless
        if actor_public_id in (row.requested_by_ref, getattr(row, f"{other}_approved_by_ref")):
            raise ZoikoError(ErrorCode.POLICY_DENIED)           # three different people
        setattr(row, f"{mine}_approved_by_ref", actor_public_id)
        setattr(row, f"{mine}_approved_at", utc_now(clock))
        if row.source_approved_by_ref and row.receiving_approved_by_ref:
            row.state = CorridorState.APPROVED
        row.save()
        _audit(actor_public_id, f"approved_{side}", row)
        return corridor_dict(row)


def end(*, corridor_ref: str, reason: Any, actor_public_id: str, decision: policy.Decision,
        organization_ref: str | None) -> dict[str, Any]:
    """Either side may stop a corridor, with a reason: a waiting one is refused, an approved one
    is ended. Support or a safety officer."""
    _check(decision, actor_public_id, "attest:platform" if decision.role_code == "R12"
           else "write:platform", organization_ref, frozenset({"R11", "R12"}))
    why = _note(reason)
    with transaction.atomic():
        row = _own(corridor_ref)
        if row.state not in (CorridorState.REQUESTED, CorridorState.APPROVED):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.state = (CorridorState.REFUSED if row.state == CorridorState.REQUESTED
                     else CorridorState.REVOKED)
        row.reason, row.ended_by_ref = why, actor_public_id
        row.save()
        _audit(actor_public_id, row.state, row)
        return corridor_dict(row)


def _own(ref: str) -> TransferCorridor:
    found = TransferCorridor.objects.select_for_update().filter(public_id=ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


def listing() -> list[dict[str, Any]]:
    """Every corridor (platform tenant bound): waiting ones first, then newest."""
    rows = sorted(TransferCorridor.objects.filter(**_scope()),
                  key=lambda c: (c.state != CorridorState.REQUESTED, -c.created_at.timestamp()))
    return [corridor_dict(c) for c in rows[:300]]


def authorized(source: str, receiving: str, purpose: str) -> bool:
    """Is there an approved corridor from `source` to `receiving` for this purpose? Same country
    is never a transfer. Call with the platform tenant bound."""
    if (source or "").upper() == (receiving or "").upper():
        return True
    return TransferCorridor.objects.filter(
        source_country=(source or "").upper(), receiving_country=(receiving or "").upper(),
        purpose=purpose, state=CorridorState.APPROVED, **_scope()).exists()
