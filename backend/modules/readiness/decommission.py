"""A customer, or the whole cell, stays on HOLD while obligations remain (GHE-15 A-10, D-10;
DEV-465).

GHE-15 A-10: "Cell decommissioned with open legal holds -> Deletion denied; retain evidence and hold
state." D-10: "Full cell deletion before obligations and exports resolved -> Decommission remains
HOLD with evidence." The app never deletes a customer itself: its database role cannot delete
ordinary rows, and tearing down a cell is an infrastructure step. This check is what that step
must pass. `check()` counts, for each customer, what is still owed:

  legal_holds           patients under a clinic's standing legal hold (DEV-437)
  open_rights_requests  data-rights requests not yet answered
  exports_owed          of those, a patient's copy of their data still owed (access, portability)
  lawful_holds          erasures waiting on a lawful hold
  undelivered           messages to partner systems not yet delivered
and, on Zoiko's own record, incidents whose regulator report is still due (DEV-452).

Any count above zero is HOLD. Every check is audited on Zoiko's record with the counts, so the
evidence of why it was held stays. Counts only: no patient, no names.
"""
from __future__ import annotations

from typing import Any

from foundation.cell_context import tenant_transaction
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.integration import api as integration
from modules.rights import api as rights
from modules.trust import api as trust

HOLD, CLEAR = "hold", "clear"


def _platform() -> dict[str, Any] | None:
    return next((t for t in trust.list_tenants()
                 if t["type"] == "platform" and t["status"] == "active"), None)


def _customer(tenant: dict[str, Any]) -> dict[str, Any]:
    with tenant_transaction(trust.context_for(tenant["public_id"])):
        owed = {**rights.obligations(), "undelivered": integration.undelivered_count()}
    blockers = {k: v for k, v in owed.items() if v}
    return {"id": tenant["public_id"], "name": tenant.get("name", ""),
            "state": HOLD if blockers else CLEAR, "blockers": blockers}


def _reports_due() -> int:
    return sum(1 for i in trust.list_incidents()
               if i["report_due_at"] and not i["reported_at"])


def check(*, customer_ref: str = "", actor_ref: str = "system",
          clock: Clock | None = None) -> dict[str, Any]:
    """HOLD or CLEAR for one customer (`customer_ref`) or the whole cell, with what holds it."""
    tenants = [t for t in trust.list_tenants() if t["type"] != "platform"]
    if customer_ref:
        tenants = [t for t in tenants if t["public_id"] == customer_ref]
    customers = [_customer(t) for t in tenants]
    platform = _platform()
    reports_due = 0
    if platform is not None and not customer_ref:
        with tenant_transaction(trust.context_for(platform["public_id"])):
            reports_due = _reports_due()
    held = [c for c in customers if c["state"] == HOLD]
    # Without Zoiko's own record the regulator reports cannot be checked: a cell check holds.
    unknown = platform is None and not customer_ref
    state = HOLD if held or reports_due or unknown else CLEAR
    result = {
        "scope": "customer" if customer_ref else "cell",
        "state": state,
        "customers": customers,
        "regulator_reports_due": reports_due,
        "checked_at": utc_now(clock).isoformat(),
    }
    if platform is not None:
        totals: dict[str, int] = {}
        for c in held:
            for k, v in c["blockers"].items():
                totals[k] = totals.get(k, 0) + v
        with tenant_transaction(trust.context_for(platform["public_id"])):
            record(actor_ref=actor_ref, action="readiness.decommission_checked",
                   object_type="cell" if not customer_ref else "tenant",
                   object_ref=customer_ref or "cell",
                   outcome=AuditOutcome.DENIED if state == HOLD else AuditOutcome.ALLOWED,
                   details={"state": state, "customers_held": len(held),
                            "regulator_reports_due": reports_due, **totals})
    return result
