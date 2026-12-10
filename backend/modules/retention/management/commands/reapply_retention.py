"""Run after restoring a backup (GHE-15 D-07, DEV-466): anonymise again what approved retention
batches had already anonymised, leaving out people under a lawful hold.

    python manage.py reapply_retention

Prints counts only. Safe to run any number of times.
"""
from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from modules.retention.after_restore import reapply_all_tenants


class Command(BaseCommand):
    help = "After a restore: re-apply every completed retention batch (legal holds respected)."

    def handle(self, *args: Any, **options: Any) -> None:
        done = reapply_all_tenants()
        self.stdout.write(f"customers={done['customers']} batches={done['batches']} "
                          f"anonymised_again={done['anonymised_again']}")
