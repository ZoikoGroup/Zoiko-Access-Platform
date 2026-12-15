"""`migrate`, refusing a backwards step outside development (GHE-20 F-06, DEV-618).

F-06: "Code rollback would delete required data -> Destructive rollback prohibited; restore
compatibility instead." Migrations here may only add (test_contracts.py, DEV-212), so rolling the
CODE back never needs a backwards migration. Unapplying one drops what it added, data included. So
outside development a plan that would unapply anything is refused, naming what it would undo.

A person who really must (a merge that renamed a migration, a fresh staging copy) says so with
`--allow-backwards "<why>"`: the reason is printed with the plan, and must be at least 10
characters. In development (DEBUG on) backwards steps work as before.
"""
from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.management.base import CommandError, CommandParser
from django.core.management.commands.migrate import Command as DjangoMigrate
from django.db import connections
from django.db.migrations.exceptions import AmbiguityError
from django.db.migrations.executor import MigrationExecutor

MIN_REASON = 10


def backwards_steps(database: str, app_label: str | None, migration_name: str | None
                    ) -> list[str]:
    """The migrations this `migrate` would unapply, as "app.name"; empty for a forwards plan."""
    if not app_label or not migration_name:
        return []                                  # "migrate" or "migrate app" only goes forwards
    executor = MigrationExecutor(connections[database])
    targets: list[tuple[str, str | None]]
    if migration_name == "zero":
        targets = [(app_label, None)]
    else:
        try:
            found = executor.loader.get_migration_by_prefix(app_label, migration_name)
        except (KeyError, AmbiguityError):         # Django's own error message is clearer
            return []
        targets = [(app_label, found.name)]
    plan = executor.migration_plan(targets)
    return [f"{m.app_label}.{m.name}" for m, backwards in plan if backwards]


class Command(DjangoMigrate):
    help = DjangoMigrate.help + " Backwards steps are refused outside development (F-06)."

    def add_arguments(self, parser: CommandParser) -> None:
        super().add_arguments(parser)
        parser.add_argument(
            "--allow-backwards", dest="allow_backwards", default="",
            help="Why unapplying migrations here is safe (at least 10 characters). Outside "
                 "development a backwards plan is refused without it (F-06).")

    def handle(self, *args: Any, **options: Any) -> None:
        reason = " ".join(str(options.get("allow_backwards") or "").split())
        undo = backwards_steps(options.get("database") or "default",
                               options.get("app_label"), options.get("migration_name"))
        if undo and not settings.DEBUG:
            more = f" and {len(undo) - 10} more" if len(undo) > 10 else ""
            listed = ", ".join(undo[:10]) + more
            if len(reason) < MIN_REASON:
                raise CommandError(
                    f"Refused: this would unapply {len(undo)} migration(s) ({listed}) and drop "
                    "what they added, data included. Roll the code back instead: migrations only "
                    "add, so older code runs on this schema. If you must, give "
                    '--allow-backwards "<why>".')
            self.stdout.write(f"Unapplying {len(undo)} migration(s) ({listed}). Reason given: "
                              f"{reason}")
        super().handle(*args, **options)
