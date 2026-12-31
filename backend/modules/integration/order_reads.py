"""A partner reads the status of ONE order it was given (GHE-13 T-11, GHE-06 AT-24; DEV-778).

This is the only patient-related read the public API has, and it is deliberately narrow. The answer
is the order's reference, kind and status and nothing else: no name, no patient reference, no
result value. It works only when ALL of these hold, and every failure after the purpose check is
the same 404, so a partner cannot learn whether an order exists:

  * the key holds the scope `orders:read` (a token only for what the person agreed to);
  * the call states its lawful purpose, `Zoiko-Purpose: fulfil_order`. Missing or any other
    purpose is refused before anything is looked up;
  * the order is this key's clinic's own order;
  * the order was sent to the organisation this partner speaks for (the relationship);
  * the order is still open;
  * the patient agreed to that partner knowing who they are, and still agrees.

Each read is audited in the clinic's chain, refused ones too, with the reason kept inside."""
from __future__ import annotations

from typing import Any

from foundation.cell_context import require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.api import AuditOutcome, record
from modules.exchange import api as exchange
from modules.trust import api as trust

from .models import PartnerClient
from .notices import OPEN_ORDER

PURPOSE = "fulfil_order"
SANDBOX_ORDER = {"state": "accepted", "kind": "lab_order", "preliminary": False}


def _refuse(client_ref: str, order_ref: str, reason: str) -> dict[str, Any]:
    """Audited here; the caller raises the 404 AFTER its transaction commits, or the audit of the
    refusal would be rolled back with it."""
    record(actor_ref=client_ref, action="integration.order_read_refused",
           object_type="exchange_request", object_ref=order_ref[:64], outcome=AuditOutcome.DENIED,
           reason_code=reason)
    return {"refused": reason}


def read_order(*, client_ref: str, environment: str, order_ref: str, purpose: str | None
               ) -> dict[str, Any]:
    """Call with the clinic's tenant bound. A refusal comes back as {"refused": reason}."""
    from .fhir import _platform_ctx

    if purpose != PURPOSE:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["purpose"])
    if environment == "sandbox":
        return {"id": order_ref, "environment": "sandbox", **SANDBOX_ORDER}
    ctx = require_context()
    clinic = trust.tenant_public_id(ctx.tenant_id)
    client = PartnerClient.objects.filter(public_id=client_ref, cell_id=ctx.cell_id,
                                          tenant_id=ctx.tenant_id).first()
    with tenant_transaction(_platform_ctx()):
        order = exchange.delivery_lookup(order_ref)
    if order is None or order["from_tenant_ref"] != clinic:
        return _refuse(client_ref, order_ref, "not_this_clinics")
    if client is None or not client.speaks_for or client.speaks_for != order["to_tenant_ref"]:
        return _refuse(client_ref, order_ref, "no_relationship")
    if order["state"] not in OPEN_ORDER:
        return _refuse(client_ref, order_ref, "order_not_open")
    if order["consent"] != "granted":
        return _refuse(client_ref, order_ref, "no_consent")
    record(actor_ref=client_ref, action="integration.order_read", object_type="exchange_request",
           object_ref=order_ref, outcome=AuditOutcome.ALLOWED, reason_code=PURPOSE)
    return {"id": order_ref, "environment": "live", "state": order["state"],
            "kind": order["kind"], "preliminary": bool(order["preliminary"])}
