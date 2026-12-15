"""The customer's rule: every staff login must sign in with an outside identity provider (DEV-614).

DEV-523 added outside sign-in as an addition to the password form. A customer whose staff all
have company accounts (Microsoft Entra, Okta, Google Workspace) may want the password form closed
for staff, so leaving the company's directory ends access to Zoiko too.

- The customer's administrator turns it on (`Tenant.staff_sso_required`). Patients and the family
  members acting for them are never affected.
- To turn it on, the administrator must have an active outside sign-in themselves, and the
  server must offer at least one provider: otherwise they would be the first one locked out.
- While it is on, a staff password login is refused, but only after the password is right, so it
  tells nobody anything they did not already know. The refusal says to use the provider.
- While it is on, a staff member cannot unlink their last active outside sign-in.
- If the server stops offering every provider (a configuration change), the rule is not
  enforced and passwords work again: a mistake in configuration must not lock a customer out.
  The administrator's screen says so.
- Sessions already open stay open until they end; the rule applies at the next sign-in.
"""
from __future__ import annotations

from typing import Any

from django.db import transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.api import AuditOutcome, record

from .models import Actor, ExternalIdentity, Status, Tenant
from .sso import providers


def _is_staff(actor_type: str) -> bool:
    from .auth import is_staff_login  # noqa: PLC0415 - auth imports this module lazily

    return is_staff_login(actor_type)


def enforced(tenant: Tenant) -> bool:
    """Is the rule in force for this customer right now (set, and a provider is offered)?"""
    return bool(tenant.staff_sso_required) and bool(providers())


def refuses_password(tenant: Tenant, actor: Actor) -> bool:
    """Must this login use an outside provider instead of its password?"""
    return enforced(tenant) and _is_staff(actor.actor_type)


def _patient_types() -> tuple[str, ...]:
    from .auth import STAFF_ONLY_PATIENT_TYPES  # noqa: PLC0415

    return tuple(STAFF_ONLY_PATIENT_TYPES)


def has_active_link(actor: Actor | str) -> bool:
    ctx = require_context()
    rows = ExternalIdentity.objects.filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, unlinked_at__isnull=True,
        provider__in=list(providers()))
    if isinstance(actor, str):
        return rows.filter(actor__public_id=actor).exists()
    return rows.filter(actor=actor).exists()


def _tenant() -> Tenant:
    ctx = require_context()
    return Tenant.objects.get(id=ctx.tenant_id, cell_id=ctx.cell_id)


def set_staff_requirement(enabled: object, *, by: str) -> bool:
    """The customer's administrator requires outside sign-in for every staff login (or stops)."""
    if not isinstance(enabled, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["required"])
    if enabled and not providers():
        raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["provider"])
    if enabled and not has_active_link(by):
        raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["sso"])
    ctx = require_context()
    with transaction.atomic():
        Tenant.objects.filter(id=ctx.tenant_id, cell_id=ctx.cell_id).update(
            staff_sso_required=enabled)
        record(actor_ref=by, action="tenant.staff_sso", object_type="tenant",
               object_ref=str(ctx.tenant_id)[:36], outcome=AuditOutcome.ALLOWED,
               reason_code="required" if enabled else "not_required")
    return enabled


def staff_without_sso() -> int:
    """How many active staff logins have no active outside sign-in (for the administrator)."""
    ctx = require_context()
    offered = list(providers())
    actors = Actor.objects.filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, status=Status.ACTIVE,
        credential__isnull=False).exclude(actor_type__in=_patient_types())
    linked = set(ExternalIdentity.objects.filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, unlinked_at__isnull=True,
        provider__in=offered).values_list("actor_id", flat=True))
    return sum(1 for a in actors.only("id") if a.pk not in linked)


def status(actor_public_id: str) -> dict[str, Any]:
    tenant = _tenant()
    return {
        "required": bool(tenant.staff_sso_required),
        "enforced": enforced(tenant),
        "providers_offered": len(providers()),
        "mine_linked": has_active_link(actor_public_id),
        "staff_without_sso": staff_without_sso(),
    }
