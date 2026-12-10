"""Refuse to tear down a customer or the cell while obligations remain (GHE-15 A-10, D-10;
DEV-465). Run by any decommission or teardown step BEFORE it deletes anything; a non-zero exit
stops it.

    python manage.py decommission_check                  # the whole cell
    python manage.py decommission_check --customer <id>  # one customer

Prints HOLD with the counts that hold it, or CLEAR. Counts only, never a person.
"""
from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from modules.readiness.decommission import HOLD, check


class Command(BaseCommand):
    help = "Exit non-zero (HOLD) while legal holds, rights requests, exports or reports remain."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--customer", default="")

    def handle(self, *args: Any, **options: Any) -> None:
        found = check(customer_ref=options["customer"], actor_ref="decommission_check")
        if options["customer"] and not found["customers"]:
            raise CommandError("refused: no such customer in this cell")
        for c in found["customers"]:
            if c["blockers"]:
                parts = ", ".join(f"{k}={v}" for k, v in sorted(c["blockers"].items()))
                self.stdout.write(f"HOLD {c['id']}: {parts}")
        for owed in ("regulator_reports_due", "incidents_open", "followups_waiting"):
            if found[owed]:
                self.stdout.write(f"HOLD platform: {owed}={found[owed]}")
        if found["state"] == HOLD:
            raise CommandError("decommission held: obligations remain (see above)")
        self.stdout.write(f"CLEAR ({found['scope']})")
