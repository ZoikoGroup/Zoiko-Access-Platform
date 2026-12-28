"""Run after restoring a backup (GHE-15 D-06, DEV-745), next to `check_workflow_history`:

    python manage.py check_evidence_hashes

Re-reads every stored file (clinical note, claim and lab report attachments) of every active
customer and compares it with the hash kept when it was stored. A file that differs, or cannot be
read, is marked an integrity exception (it is not opened any more) and a platform safety incident
is raised; the command then exits with an error so a restore runbook stops there. Prints counts
only: never a file, patient or clinic.
"""
from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from modules.readiness.evidence_check import check


class Command(BaseCommand):
    help = "After a restore: compare stored files with their recorded hash; mark exceptions."

    def handle(self, *args: Any, **options: Any) -> None:
        checked, failed, customers = check()
        if failed:
            raise CommandError(
                f"evidence_failed={failed} of {checked} in {customers} customer(s): each is an "
                "integrity exception and a safety incident is open. Compare with the audit trail "
                "and the backup before any repair.")
        self.stdout.write(f"evidence_failed=0 checked={checked}")
