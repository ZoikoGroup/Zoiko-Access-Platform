"""Run after restoring a backup (GHE-18 C-09, DEV-624), next to `reapply_retention`:

    python manage.py check_workflow_history

Replays every live workflow of every active customer against its stored, chained history. Any that
no longer agree are already frozen (nothing can move them, closing included); this raises the
platform safety incident NOW rather than at the next hourly check, and exits with an error so a
restore runbook stops there. Prints a count only: never a subject, patient or clinic.
"""
from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from modules.orchestration.integrity import check


class Command(BaseCommand):
    help = "After a restore: check every live workflow against its history; flag a safety event."

    def handle(self, *args: Any, **options: Any) -> None:
        failed = check()
        if failed:
            raise CommandError(
                f"workflows_disagreeing={failed}: a safety incident is open. Compare each with "
                "the audit trail before any repair.")
        self.stdout.write("workflows_disagreeing=0")
