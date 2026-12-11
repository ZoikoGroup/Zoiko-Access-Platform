"""Freeze today's HTTP API as the contract of a release (API trace T-04, DEV-597).

    python manage.py freeze_api_contract 2026.12.10-baseline

Run it when a release goes out, next to `freeze_event_contract`. From then on `test_contracts.py`
refuses any change that would break a client of that release unless the API's major version went
up (see foundation/contracts.py). Refuses to freeze an API that already breaks the previous frozen
release, so a breaking change cannot be waved through by freezing over it.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.utils.module_loading import import_string

from foundation.contracts import api_breaking_changes, api_surface
from foundation.timeutil import utc_now

FROZEN = Path(__file__).resolve().parents[2] / "released_api.json"
# The API document is built by the api layer, which foundation never imports: it is named here and
# loaded only when the command runs.
SPEC_BUILDER = "api.openapi.build_spec"
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")


def load_frozen() -> dict[str, Any] | None:
    if not FROZEN.exists():
        return None
    return json.loads(FROZEN.read_text(encoding="utf-8"))


def current_surface() -> dict[str, Any]:
    return api_surface(import_string(SPEC_BUILDER)())


class Command(BaseCommand):
    help = "Freeze the current HTTP API as the contract of a named release."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("release", help="the release name, e.g. 2026.12.10-a1b2c3d")

    def handle(self, *args: Any, **options: Any) -> None:
        release = options["release"]
        if not _NAME.match(release):
            raise CommandError("A release name is letters, digits, dots, dashes or underscores.")
        current = current_surface()
        previous = load_frozen()
        if previous is not None:
            problems = api_breaking_changes(previous["surface"], current)
            if problems:
                raise CommandError("These changes break the frozen release "
                                   f"{previous['release']}: " + "; ".join(problems))
        body = {"release": release, "frozen_at": utc_now().date().isoformat(),
                "surface": current}
        FROZEN.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        self.stdout.write(f"Froze {len(current['operations'])} operations as {release}.")
