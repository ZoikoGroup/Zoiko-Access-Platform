"""Suspending, reinstating or ending a customer's contract takes two different people.

One support person REQUESTS it, with a reason. Nothing changes until a DIFFERENT support person
APPROVES it; the person who asked can only cancel their own request. A suspended customer cannot
sign in and its open sessions stop working (the sign-in and token checks already require an active
customer). The platform's own tenant can never be suspended.

Ending the contract (H-05, DEV-867) is permanent: the customer becomes `ended` and no request can
bring it back. It works from active or suspended, needs the same continuity plan as a suspension
when patients are still in the middle of something, and cannot be APPROVED while any referral or
partner request is still open: the plan has to have been carried out first.
"""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from foundation.cell_context import require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.exchange import api as exchange
from modules.policy import api as policy

from .models import (
    Status,
    Suspension,
    SuspensionKind,
    SuspensionStatus,
    Tenant,
    TenantType,
)
from .releases import _clean
from .services import context_for, list_tenants

WRITE_PLATFORM = "write:platform"
MAX_LIST = 100
_NEEDS = {
    SuspensionKind.SUSPEND: {Status.ACTIVE},
    SuspensionKind.REINSTATE: {Status.SUSPENDED},
    SuspensionKind.END: {Status.ACTIVE, Status.SUSPENDED},
}
_BECOMES = {
    SuspensionKind.SUSPEND: Status.SUSPENDED,
    SuspensionKind.REINSTATE: Status.ACTIVE,
    SuspensionKind.END: Status.ENDED,
}
_CUSTOMER_ACTION = {
    SuspensionKind.SUSPEND: "tenant.suspended",
    SuspensionKind.REINSTATE: "tenant.reinstated",
    SuspensionKind.END: "tenant.contract_ended",
}
_NEEDS_PLAN = {SuspensionKind.SUSPEND, SuspensionKind.END}


def suspension_dict(row: Suspension) -> dict[str, Any]:
    return {
        "public_id": row.public_id,
        "customer_ref": row.customer_ref,
        "kind": row.kind,
        "reason": row.reason,
        "status": row.status,
        "requested_by_ref": row.requested_by_ref,
        "decided_by_ref": row.decided_by_ref,
        "decision_note": row.decision_note,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "created_at": row.created_at.isoformat(),
        "continuity_plan": row.continuity_plan,
        "open_items": row.open_items,
    }


def _receipt(decision: policy.Decision, actor: str, org: str | None) -> None:
    policy.check_receipt(
        decision,
        actor_public_id=actor,
        operation=WRITE_PLATFORM,
        organization_public_id=org,
        subject_ref=None,
    )


def _customer(customer_public_id: str) -> dict[str, str]:
    found = next((t for t in list_tenants() if t["public_id"] == customer_public_id), None)
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if found["type"] == TenantType.PLATFORM:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["customer"])
    return found


def _own(request_ref: str) -> Suspension:
    ctx = require_context()
    row = (
        Suspension.objects.select_for_update()
        .filter(public_id=request_ref, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)
        .first()
    )
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row


def request_change(
    *,
    customer_public_id: str,
    kind: object,
    reason: object,
    actor_public_id: str,
    platform_organization_public_id: str | None,
    decision: policy.Decision,
    open_items: int = 0,
    continuity_plan: object = "",
) -> dict[str, Any]:
    """Ask to suspend an active customer or reinstate a suspended one. Needs the right to write
    the platform. Only one request can be waiting for a customer at a time.

    TEMPORARY RULE (DEV-193, GHE-18 H-05): when the customer still has patients in the middle of
    something (`open_items`: open referrals and partner requests, counted by the caller), asking to
    suspend it needs a continuity plan saying who looks after them (20 to 1000 characters)."""
    _receipt(decision, actor_public_id, platform_organization_public_id)
    if kind not in SuspensionKind.values:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["action"])
    clean_reason = _clean(reason, "reason", 500, required=True)
    plan = _clean(continuity_plan or "", "continuity_plan", 1000, required=False, multiline=True)
    if kind in _NEEDS_PLAN and open_items > 0 and len(plan) < 20:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["continuity_plan"])
    found = _customer(customer_public_id)
    if found["status"] not in _NEEDS[SuspensionKind(kind)]:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    try:
        with tenant_transaction(), transaction.atomic():
            row = Suspension.objects.create(
                customer_ref=customer_public_id,
                kind=kind,
                reason=clean_reason,
                requested_by_ref=actor_public_id,
                continuity_plan=plan,
                open_items=max(open_items, 0),
            )
            record(
                actor_ref=actor_public_id,
                action="platform.suspension_request",
                object_type="tenant",
                object_ref=customer_public_id,
                outcome=AuditOutcome.ALLOWED,
                details={"kind": kind},
            )
    except IntegrityError:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None
    return suspension_dict(row)


def decide_change(
    *,
    request_ref: str,
    approve: bool,
    note: object,
    actor_public_id: str,
    platform_organization_public_id: str | None,
    decision: policy.Decision,
    clock: Clock | None = None,
    open_items_now: int = 0,
) -> dict[str, Any]:
    """A DIFFERENT support person approves (which applies it now) or rejects a waiting request.
    The person who asked is refused. Approving checks the customer's status again, so a request
    that no longer fits (already suspended, say) is refused and stays waiting.

    Approving the end of a contract while `open_items_now` (referrals and partner requests still
    open, counted by the caller just before) is above zero is refused with 409 `open_items`, and
    the request keeps waiting: the continuity plan has not been carried out yet (H-05)."""
    _receipt(decision, actor_public_id, platform_organization_public_id)
    clean_note = _clean(note, "note", 300, required=False)
    with tenant_transaction(), transaction.atomic():
        row = _own(request_ref)
        if row.status != SuspensionStatus.PENDING:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if row.requested_by_ref == actor_public_id:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        kind = SuspensionKind(row.kind)
        if approve:
            current = _customer(row.customer_ref)
            if current["status"] not in _NEEDS[kind]:
                raise ZoikoError(ErrorCode.CONFLICT_VERSION)
            if kind == SuspensionKind.END and open_items_now > 0:
                raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["open_items"])
            Tenant.objects.filter(public_id=row.customer_ref).update(status=_BECOMES[kind])
            # Requests still open with this customer wait on a person at the other side (DEV-169).
            if kind != SuspensionKind.REINSTATE:
                exchange.hold_open_for(row.customer_ref, actor_ref=actor_public_id)
            else:
                exchange.release_open_for(row.customer_ref, actor_ref=actor_public_id)
        row.status = SuspensionStatus.APPLIED if approve else SuspensionStatus.REJECTED
        row.decided_by_ref, row.decision_note = actor_public_id, clean_note
        row.decided_at = utc_now(clock)
        row.entity_version += 1
        row.save(
            update_fields=[
                "status",
                "decided_by_ref",
                "decision_note",
                "decided_at",
                "entity_version",
                "updated_at",
            ]
        )
        record(
            actor_ref=actor_public_id,
            action="platform.suspension_approve" if approve else "platform.suspension_reject",
            object_type="tenant",
            object_ref=row.customer_ref,
            outcome=AuditOutcome.ALLOWED,
            details={"kind": row.kind},
        )
        done = suspension_dict(row)
    if approve:  # the customer's own chain records it too (who did it, no more)
        with tenant_transaction(context_for(done["customer_ref"])):
            record(
                actor_ref=actor_public_id,
                action=_CUSTOMER_ACTION[kind],
                object_type="tenant",
                object_ref=done["customer_ref"],
                outcome=AuditOutcome.ALLOWED,
            )
    return done


def cancel_change(
    *,
    request_ref: str,
    actor_public_id: str,
    platform_organization_public_id: str | None,
    decision: policy.Decision,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """The person who asked takes their own waiting request back. Nobody else can."""
    _receipt(decision, actor_public_id, platform_organization_public_id)
    with tenant_transaction(), transaction.atomic():
        row = _own(request_ref)
        if row.status != SuspensionStatus.PENDING:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if row.requested_by_ref != actor_public_id:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        row.status, row.decided_by_ref = SuspensionStatus.CANCELLED, actor_public_id
        row.decided_at = utc_now(clock)
        row.entity_version += 1
        row.save(
            update_fields=["status", "decided_by_ref", "decided_at", "entity_version", "updated_at"]
        )
        record(
            actor_ref=actor_public_id,
            action="platform.suspension_cancel",
            object_type="tenant",
            object_ref=row.customer_ref,
            outcome=AuditOutcome.ALLOWED,
            details={"kind": row.kind},
        )
        return suspension_dict(row)


def change_target(request_ref: str) -> tuple[str, str] | None:
    """The customer and kind of one request, or None. The platform tenant is bound."""
    ctx = require_context()
    row = (
        Suspension.objects.filter(
            public_id=request_ref, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)
        .values_list("customer_ref", "kind")
        .first()
    )
    return (row[0], row[1]) if row else None


def list_changes(limit: int = 50) -> list[dict[str, Any]]:
    """Waiting requests first, then the newest. The caller has authorized `read:platform`."""
    ctx = require_context()
    rows = list(Suspension.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id))
    rows.sort(key=lambda r: (r.status != SuspensionStatus.PENDING, -r.created_at.timestamp()))
    return [suspension_dict(r) for r in rows[: max(1, min(limit, MAX_LIST))]]
