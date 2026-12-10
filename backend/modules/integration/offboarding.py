"""Ending every outside connection a customer has, in one step (API trace T-56; DEV-594).

Offboarding revokes every transport credential the customer holds: each partner key (pending ones
too, so a key not yet issued can never be) and each webhook address. Their sealed secrets are
destroyed, so nothing can sign as them again, even with database access. Deliveries still waiting
are closed, never sent. Nothing else is removed: messages received, deliveries made, checks
recorded and the audit trail are the mandatory evidence, and they stay. The answer says what was
revoked and what is kept.

Only a customer administrator may do it, with a stated reason, a typed confirmation and a recent
second step (the endpoint asks for that). It can be run again; a second run finds nothing to revoke.
"""
from __future__ import annotations

from typing import Any

from django.db import transaction

from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy

from .inbound import _managed, _scope
from .models import (
    ClientState,
    DeliveryState,
    EndpointState,
    InboundEvent,
    PartnerClient,
    WebhookDelivery,
    WebhookEndpoint,
)
from .services import _customer_ref

REASONS = ("contract_ended", "security_concern", "customer_leaving", "other")
CONFIRM = "END ALL CONNECTIONS"


def offboard(
    *, reason: Any, confirm: Any, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None, clock: Clock | None = None,
) -> dict[str, Any]:
    _managed(decision, actor_public_id, organization_ref)
    if not isinstance(reason, str) or reason not in REASONS:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["reason"])
    if confirm != CONFIRM:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["confirm"])
    now = utc_now(clock)
    with transaction.atomic():
        keys = list(PartnerClient.objects.select_for_update()
                    .filter(**_scope()).exclude(state=ClientState.REVOKED))
        for key in keys:
            key.state = ClientState.REVOKED
            key.secret_enc = key.previous_secret_enc = ""
            key.previous_secret_until = None
            key.entity_version += 1
            key.save(update_fields=["state", "secret_enc", "previous_secret_enc",
                                    "previous_secret_until", "entity_version", "updated_at"])
            record(actor_ref=actor_public_id, action="integration.partner_revoke",
                   object_type="partner_client", object_ref=key.public_id,
                   outcome=AuditOutcome.ALLOWED, reason_code="offboarded")
        addresses = list(WebhookEndpoint.objects.select_for_update()
                         .filter(**_scope()).exclude(state=EndpointState.REVOKED))
        for ep in addresses:
            ep.state, ep.secret_enc = EndpointState.REVOKED, ""
            ep.entity_version += 1
            ep.save(update_fields=["state", "secret_enc", "entity_version", "updated_at"])
            record(actor_ref=actor_public_id, action="integration.revoke",
                   object_type="webhook_endpoint", object_ref=ep.public_id,
                   outcome=AuditOutcome.ALLOWED, reason_code="offboarded")
        closed = (WebhookDelivery.objects
                  .filter(state__in=(DeliveryState.PENDING, DeliveryState.RETRYING), **_scope())
                  .update(state=DeliveryState.DEAD_LETTER, last_error="offboarded",
                          updated_at=now))
        kept = {
            "partner_keys": PartnerClient.objects.filter(**_scope()).count(),
            "webhook_addresses": WebhookEndpoint.objects.filter(**_scope()).count(),
            "deliveries": WebhookDelivery.objects.filter(**_scope()).count(),
            "messages_received": InboundEvent.objects.filter(**_scope()).count(),
        }
        revoked = {"partner_keys": len(keys), "webhook_addresses": len(addresses),
                   "deliveries_closed": closed}
        record(actor_ref=actor_public_id, action="integration.offboarded",
               object_type="customer", object_ref=_customer_ref(),
               outcome=AuditOutcome.ALLOWED, reason_code=reason,
               details={**{f"revoked_{k}": v for k, v in revoked.items()},
                        **{f"kept_{k}": v for k, v in kept.items()}})
    return {"reason": reason, "at": now.isoformat(), "revoked": revoked, "kept": kept}
