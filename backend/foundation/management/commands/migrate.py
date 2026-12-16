"""`migrate`, but never backwards by accident (GHE-18 F-06, DEV-638).

Migrations here only ever add (tests/test_contracts.py), so rolling the code back never needs a
step that loses data. Running `migrate <app> <earlier migration>` by hand is the one way left to
undo a step, and a step undone can drop a column or a table with its rows. So this refuses any plan
that goes backwards unless the person says so on purpose with `--allow-backwards`, and then it still
prints what it is about to undo. The fix for a bad release is to restore compatibility going
forward, not to delete data.
"""
from __future__ import annotations

from typing import Any

from django.core.management.base import CommandError
from django.core.management.commands.migrate import Command as DjangoMigrate
from django.db.migrations.executor import MigrationExecutor

REFUSAL = ("refused: this would undo {steps}. A migration is never rolled back by hand because "
           "it can delete data; restore compatibility going forward instead. If you must, run "
           "again with --allow-backwards.")


class Command(DjangoMigrate):
    def add_arguments(self, parser: Any) -> None:
        super().add_arguments(parser)
        parser.add_argument("--allow-backwards", action="store_true",
                            help="allow undoing migrations (can delete data)")

    def handle(self, *args: Any, **options: Any) -> Any:
        allowed = options.get("allow_backwards", False)
        real = MigrationExecutor.migrate
        command = self

        def guarded(executor: MigrationExecutor, targets: Any, plan: Any = None, *rest: Any,
                    **named: Any) -> Any:
            steps = plan if plan is not None else executor.migration_plan(targets)
            undone = [f"{m.app_label}.{m.name}" for m, backwards in steps if backwards]
            if undone:
                if not allowed:
                    raise CommandError(REFUSAL.format(steps=", ".join(undone)))
                command.stdout.write(f"undoing, on request: {', '.join(undone)}")
            return real(executor, targets, plan, *rest, **named)

        MigrationExecutor.migrate = guarded          # type: ignore[method-assign,assignment]
        try:
            return super().handle(*args, **options)
        finally:
            MigrationExecutor.migrate = real         # type: ignore[method-assign]
