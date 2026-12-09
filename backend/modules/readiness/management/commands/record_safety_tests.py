"""Record a release build's test report for its safety-critical tests (GHE-08 AT50, DEV-490).

The deploy job runs it after the tests and before `release_gate`:

    python manage.py record_safety_tests --release rel-2026-12-1 --build "$ZOIKO_BUILD" \
        --report pytest-report.xml

The report is the JUnit XML that `pytest --junitxml` writes. It keeps, for the release, the result
of every test named by a verified hazard control and prints any that did not pass. It never fails
by itself: `release_gate` refuses the release while one did not pass.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from foundation.cell_context import tenant_transaction
from foundation.errors import ZoikoError
from modules.readiness.safety_tests import record_run
from modules.trust import api as trust


class Command(BaseCommand):
    help = "Keep a build's safety-critical test results for its release."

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
                                  report=path.read_bytes(), actor_ref="record_safety_tests")
        except ZoikoError as e:
            raise CommandError(f"refused: {e.code.value} {', '.join(e.fields)}") from None
        for ref in done["not_passed"]:
            self.stdout.write(f"NOT PASSED {ref}")
        self.stdout.write(f"recorded: {done['safety_tests']} safety tests of "
                          f"{done['total_tests']} in the report, "
                          f"{len(done['not_passed'])} not passed")
