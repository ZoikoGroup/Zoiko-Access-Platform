"""After a backup is restored, what retention already anonymised stays anonymised (GHE-15 D-07,
DEV-466).

GHE-15 D-07: "Backup includes data under expiring retention category -> Retention/legal hold-aware
lifecycle applied." A backup taken before an approved erasure batch still holds the records that
batch anonymised. Restoring it would bring them back. So after any restore, `reapply()` runs every
completed batch again, with the cut-off fixed when it was approved, for each customer. People under
a lawful hold at that moment are still left out (as when a batch first runs). Erasers only touch
records not yet anonymised, so running it on a database that lost nothing changes nothing.

Backups themselves age out: the database keeps them BACKUP_DAYS (settings
ZOIKO_BACKUP_RETENTION_DAYS, matching `backup_retention_period` / `retained_backups` in deploy/).
A batch's records are gone from every backup that many days after it ran; the retention report
gives that date per batch (`gone_from_backups_on`). Run from `manage.py reapply_retention`, which
the restore runbook and the recovery drill call. Counts only.
"""
from __future__ import annotations

import datetime as dt

from django.conf import settings

from foundation import retention as registry
from foundation.cell_context import require_context, tenant_transaction
from modules.evidence.api import AuditOutcome, record
from modules.trust import api as trust

from .models import BatchStatus, ErasureBatch

DEFAULT_BACKUP_DAYS = 30


def backup_days() -> int:
    return max(1, int(getattr(settings, "ZOIKO_BACKUP_RETENTION_DAYS", DEFAULT_BACKUP_DAYS)))


def gone_from_backups_on(decided_at: dt.datetime | None) -> str | None:
    if decided_at is None:
        return None
    return (decided_at + dt.timedelta(days=backup_days())).date().isoformat()


def reapply() -> dict[str, int]:
    """For the bound customer: run every completed batch again. Returns batches run and records
    anonymised again (0 when nothing had come back)."""
    kinds = {c.key: c for c in registry.data_classes()}
    held = registry.persons_on_hold()
    batches = again = 0
    ctx = require_context()
    done = ErasureBatch.objects.filter(status=BatchStatus.DONE, cell_id=ctx.cell_id,
                                       tenant_id=ctx.tenant_id).order_by("decided_at")
    for batch in done:
        kind = kinds.get(batch.data_class)
        if kind is None or kind.erase is None:
            continue
        batches += 1
        again += kind.erase(batch.cutoff, held)
    if batches:
        record(actor_ref="system", action="retention.reapplied_after_restore",
               object_type="erasure_batch", object_ref="all",
               outcome=AuditOutcome.ALLOWED,
               details={"batches": batches, "anonymised_again": again,
                        "on_hold": len(held)})
    return {"batches": batches, "anonymised_again": again}


def reapply_all_tenants() -> dict[str, int]:
    total = {"customers": 0, "batches": 0, "anonymised_again": 0}
    for tenant in trust.list_tenants():
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            done = reapply()
        total["customers"] += 1
        total["batches"] += done["batches"]
        total["anonymised_again"] += done["anonymised_again"]
    return total
