"""The region's start-up check of its country packs (GHE-08 AT36, DEV-489).

AT36: "Unsigned/modified manifest rejected on regional startup." A signed pack already counts only
while its signature checks out against the stored row (DEV-210), and the worker announces a drifted
one within 15 minutes (DEV-481). This command is the start-up step: the deploy runs it after
`migrate` and before the app takes traffic, and a non-zero exit stops the start.

    python manage.py pack_check

Refused while any signed, unexpired pack was changed after signing or was signed with a key other
than this server's ZOIKO_PACK_SIGNING_KEY. It prints each such pack and why; never the key.
"""
from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from foundation.cell_context import tenant_transaction
from modules.jurisdiction import drift
from modules.trust import api as trust


class Command(BaseCommand):
    help = "Refuse a region's start while any signed country pack fails its signature check."

    def handle(self, *args: Any, **options: Any) -> None:
        platforms = [t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"]
        if not platforms:               # a first deploy: nothing is set up, so nothing is signed
            self.stdout.write("packs ok (no platform record yet, so no packs)")
            return
        if len(platforms) != 1:
            raise CommandError("refused: no single Zoiko platform record in this cell")
        with tenant_transaction(trust.context_for(platforms[0]["public_id"])):
            found = drift.drifted()
        for d in found:
            self.stdout.write(f"REJECTED {d['pack']} ({d['country']}): "
                              f"{d['reason'].replace('_', ' ')}")
        if found:
            raise CommandError(f"refused: {len(found)} signed country pack(s) fail their "
                               "signature check (see above)")
        self.stdout.write("packs ok")
