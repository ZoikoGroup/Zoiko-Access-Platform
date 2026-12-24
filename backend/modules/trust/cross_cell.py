"""Work refused for another cell is audited here, in this cell (GHE-18 AT-22, DEV-878).

foundation/cell_context.py refuses a token that claims another cell and a transaction opened for
another cell, and counts each refusal by where it happened and the cell claimed. `report()` writes
one DENIED audit row per kind into Zoiko's own platform record, outside the refused work's
transaction, so the row survives that work being rolled back. The row carries the cell claimed and
how many times, never the token, the tenant asked for or anything about a person.
"""
from __future__ import annotations

from foundation import cell_context
from foundation.cell_context import tenant_transaction
from modules.evidence.api import AuditOutcome, record

ACTION = "cell.cross_cell_refused"
REPORT_EVERY_SECONDS = 60.0


def report(counts: dict[tuple[str, str], int]) -> None:
    # Loaded here: importing the tenant services while the apps load would be too early.
    from .services import context_for, list_tenants

    platform = next((t for t in list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        raise LookupError("no platform record to audit into")    # kept for the next call
    with tenant_transaction(context_for(platform["public_id"])):
        for (where, cell), n in sorted(counts.items()):
            record(actor_ref="system", action=ACTION, object_type="cell", object_ref=cell,
                   outcome=AuditOutcome.DENIED, reason_code=where, details={"count": n})


def flush() -> int:
    """The worker job: audit what the worker itself refused (web requests report their own)."""
    return cell_context.report_refused()
