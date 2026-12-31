"""Zoiko support opens the password form for a customer's staff while the identity provider is down
(GHE-06 AT-38, DEV-761).

A customer that requires outside sign-in for staff (DEV-614) has no password fallback, so an outage
at the provider locks every one of its staff out, in the middle of care. Support may declare an
outage for ONE customer, with a reason, for at most four hours:

- the staff password form works for that customer until the time runs out (the password must still
  be right, two-step sign-in still applies, patients are unaffected);
- it is written to the customer's own audit chain and to the platform's, and one platform incident
  opens (safety impact) so someone confirms it was needed and that it was closed;
- support can end it early; it ends by itself, never extends, and a new declaration while one runs
  replaces it (still at most four hours from now).
It does nothing for a customer that has not required outside sign-in, and it never turns the
requirement off."""
from __future__ import annotations

import datetime as dt
from typing import Any

from foundation.cell_context import tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy

from .models import Tenant, TenantType

MAX_MINUTES = 240
WRITE_PLATFORM = "write:platform"


def _reason(value: Any) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not 10 <= len(text) <= 300:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["reason"])
    return text


def declare(*, customer_public_id: str, minutes: Any, reason: Any, actor_public_id: str,
            platform_organization_public_id: str | None, decision: policy.Decision,
            clock: Clock | None = None) -> dict[str, Any]:
    """Open the password form for this customer's staff. Platform tenant bound, no transaction."""
    from .incidents import open_platform_incident  # noqa: PLC0415
    from .services import context_for, list_tenants  # noqa: PLC0415

    policy.check_receipt(decision, actor_public_id=actor_public_id, operation=WRITE_PLATFORM,
                         organization_public_id=platform_organization_public_id,
                         subject_ref=None)
    if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= MAX_MINUTES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["minutes"])
    why = _reason(reason)
    found = next((t for t in list_tenants() if t["public_id"] == customer_public_id), None)
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if found["type"] == TenantType.PLATFORM:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["customer"])
    if found["staff_sso_required"] != "true":
        raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["sso"])   # nothing to open
    until = utc_now(clock) + dt.timedelta(minutes=minutes)
    with tenant_transaction(context_for(customer_public_id)):
        from foundation.cell_context import require_context  # noqa: PLC0415

        ctx = require_context()
        Tenant.objects.filter(id=ctx.tenant_id, cell_id=ctx.cell_id).update(
            sso_outage_until=until, sso_outage_reason=why)
        record(actor_ref=actor_public_id, action="tenant.sso_outage_opened", object_type="tenant",
               object_ref=str(ctx.tenant_id)[:36], outcome=AuditOutcome.ALLOWED,
               reason_code=f"{minutes}_minutes")
    with tenant_transaction():
        record(actor_ref=actor_public_id, action="platform.sso_outage_opened",
               object_type="tenant", object_ref=customer_public_id,
               outcome=AuditOutcome.ALLOWED, details={"minutes": minutes})
    open_platform_incident(
        title=f"Identity provider outage: staff password sign-in opened for {found['name']}",
        details=("Support opened the staff password form because the outside identity provider "
                 f"is down, for {minutes} minute(s). Confirm it was needed, that it ended, and "
                 "that nothing else was changed meanwhile."),
        safety_impact=True, security=True, clock=clock)
    return {"id": customer_public_id, "name": found["name"], "until": until.isoformat()}


def end(*, customer_public_id: str, actor_public_id: str,
        platform_organization_public_id: str | None, decision: policy.Decision) -> dict[str, Any]:
    """Close it early."""
    from .services import context_for, list_tenants  # noqa: PLC0415

    policy.check_receipt(decision, actor_public_id=actor_public_id, operation=WRITE_PLATFORM,
                         organization_public_id=platform_organization_public_id,
                         subject_ref=None)
    found = next((t for t in list_tenants() if t["public_id"] == customer_public_id), None)
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction(context_for(customer_public_id)):
        from foundation.cell_context import require_context  # noqa: PLC0415

        ctx = require_context()
        Tenant.objects.filter(id=ctx.tenant_id, cell_id=ctx.cell_id).update(
            sso_outage_until=None, sso_outage_reason="")
        record(actor_ref=actor_public_id, action="tenant.sso_outage_ended", object_type="tenant",
               object_ref=str(ctx.tenant_id)[:36], outcome=AuditOutcome.ALLOWED,
               reason_code="ended_early")
    return {"id": customer_public_id, "name": found["name"], "until": ""}
