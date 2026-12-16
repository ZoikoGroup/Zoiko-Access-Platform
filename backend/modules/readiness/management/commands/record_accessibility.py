"""Record a release build's accessibility robot report (GHE-18 H-06, DEV-626).

The deploy job runs it after the browser robots and before `release_gate`:

    python manage.py record_accessibility --release rel-2026-12-1 --build "$ZOIKO_BUILD" \
        --report frontend/e2e/test-results/junit.xml

The report is the JUnit XML the robots write in CI. It keeps every "accessibility: ..." scan and
prints any that did not pass. It never fails by itself: `release_gate` refuses the release while
one did not pass, or when the report held no scan.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from foundation.cell_context import tenant_transaction
from foundation.errors import ZoikoError
from modules.readiness.accessibility import record_run
from modules.trust import api as trust


class Command(BaseCommand):
    help = "Keep a build's accessibility robot results for its release."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--release", required=True)
        parser.add_argument("--build", required=True)
        parser.add_argument("--report", required=True)

    def handle(self, *args: Any, **options: Any) -> None:
        platforms = [t for t in trust.list_tenants() if t["type"] == "platform"]
        if len(platforms) != 1:
            raise CommandError("refused: no single Zoiko platform record in this cell")
        path = Path(options["report"])
        if not path.is_file():
            raise CommandError("refused: no such report file")
        try:
            with tenant_transaction(trust.context_for(platforms[0]["public_id"])):
                done = record_run(release_ref=options["release"], build=options["build"],
                                  report=path.read_bytes(), actor_ref="record_accessibility")
        except ZoikoError as e:
            raise CommandError(f"refused: {e.code.value} {', '.join(e.fields)}") from None
        for name in done["not_passed"]:
            self.stdout.write(f"NOT PASSED {name}")
        self.stdout.write(f"recorded: {done['scans']} accessibility scans, "
                          f"{len(done['not_passed'])} not passed")
