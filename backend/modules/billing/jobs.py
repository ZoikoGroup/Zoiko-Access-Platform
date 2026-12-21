"""The worker's billing pass (G-03, DEV-728): ask the payment provider again about payments whose
answer never came or could not be read, customer by customer. See foundation/periodic.py."""
from __future__ import annotations

import logging

from foundation.cell_context import bind_context


def recheck_payments_all() -> int:
    from modules.trust import api as trust  # imported late: trust is loaded after billing

    from .services import recheck_open_payments

    asked = 0
    for tenant in trust.list_tenants():
        if tenant["status"] != "active":
            continue
        try:
            # The provider is called between short transactions: bind the tenant, no transaction.
            with bind_context(trust.context_for(tenant["public_id"])):
                asked += recheck_open_payments()
        except Exception as exc:  # noqa: BLE001 - one customer's failure never stops the others
            logging.getLogger("zoiko.billing").warning(
                "payment recheck failed: %s", type(exc).__name__)
    return asked
