"""After a restore: does stored evidence still match its recorded hash? (GHE-15 D-06, DEV-745)

D-06: "Critical evidence hash differs after restore -> Case/record marked integrity exception."
Each module that keeps files (clinical notes, claims, lab reports) re-reads its own and compares
them with the SHA-256 kept when they were stored. A file that differs or cannot be read is marked
an integrity exception inside its module's customer (and is no longer opened), and one platform
incident, marked as touching patient safety, is raised naming only how many files and how many
customers. Nothing is repaired or deleted: a person looks first. Never a patient, clinic or file.
"""
from __future__ import annotations

from foundation.cell_context import tenant_transaction
from foundation.timeutil import Clock
from modules.claim import api as claims
from modules.clinicalnote import api as notes
from modules.exchange import api as exchange
from modules.trust import api as trust

INCIDENT_TITLE = "Stored evidence failed its hash check after a restore"


def check_here() -> tuple[int, int]:
    """In the CURRENT customer: (files checked, files that failed), over every kind of file."""
    checked = failed = 0
    for module in (notes, claims, exchange):
        done, bad = module.check_attachment_hashes()
        checked, failed = checked + done, failed + bad
    return checked, failed


def check(clock: Clock | None = None) -> tuple[int, int, int]:
    """Every active customer; one platform incident while any file fails. Returns
    (files checked, files that failed, customers with a failure)."""
    checked = failed = customers = 0
    for tenant in trust.list_tenants():
        if tenant["status"] != "active" or tenant["type"] == "platform":
            continue
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            done, bad = check_here()
        checked, failed, customers = checked + done, failed + bad, customers + (1 if bad else 0)
    if failed:
        trust.open_platform_incident(
            title=INCIDENT_TITLE,
            details=(f"{failed} stored file(s) in {customers} customer(s) no longer match the hash "
                     "kept when they were stored, or cannot be read. Each is marked an integrity "
                     "exception and is not opened. Compare with the audit trail and the backup "
                     "before any repair."),
            safety_impact=True, clock=clock)
    return checked, failed, customers
