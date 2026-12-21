"""Record who approved a new or changed event (GHE-13 T-02, DEV-758).

    python manage.py approve_event booking.confirmed.v1 --lead "A. Lead" --safety "B. Officer"

Approves the event as the catalogue now describes it (its schema hash). The integration lead is
always needed; the clinical safety officer too for an event about a person. Writes
foundation/event_approvals.json, which is reviewed and committed like code.
"""
from __future__ import annotations

import json
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from foundation import event_approvals
from foundation.timeutil import utc_now


class Command(BaseCommand):
    help = "Record the integration lead's (and safety officer's) approval of an event."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("event", help="the event type, e.g. booking.confirmed.v1")
        parser.add_argument("--lead", required=True, help="the integration lead's name")
        parser.add_argument("--safety", default="", help="the clinical safety officer's name")

    def handle(self, *args: Any, **options: Any) -> None:
        record = event_approvals.load()
        try:
            entry = event_approvals.approve(record, options["event"], lead=options["lead"],
                                            safety=options["safety"], on=utc_now().date())
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        event_approvals.PATH.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n",
                                        encoding="utf-8")
        self.stdout.write(f"Approved {entry['event']} ({entry['schema_hash']}).")
