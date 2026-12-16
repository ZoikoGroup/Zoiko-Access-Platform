"""A migration is never rolled back by accident (GHE-18 F-06, DEV-638)."""
import io
from unittest import mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.migrations.executor import MigrationExecutor

pytestmark = pytest.mark.django_db(transaction=True)


def run(*args, **options):
    out = io.StringIO()
    call_command("migrate", *args, stdout=out, **options)
    return out.getvalue()


def test_going_forward_still_works():
    run()                                              # already up to date: nothing to do


def test_undoing_a_migration_is_refused_unless_asked_for_on_purpose():
    before = MigrationExecutor.migrate
    with pytest.raises(CommandError, match="refused: this would undo"):
        run("readiness", "zero")
    assert MigrationExecutor.migrate is before         # the guard is not left behind


def test_the_refusal_names_what_would_be_undone():
    with pytest.raises(CommandError) as raised:
        run("readiness", "zero")
    assert "readiness.0001" in str(raised.value) and "--allow-backwards" in str(raised.value)


def test_asking_on_purpose_says_what_is_being_undone_and_then_runs_it():
    asked = []

    def pretend(executor, targets, plan=None, state=None, **kw):
        asked.append(targets)                          # stands in for the real undo
        return executor.loader.project_state()

    with mock.patch.object(MigrationExecutor, "migrate", pretend):
        said = run("readiness", "zero", allow_backwards=True)
    assert "undoing, on request" in said and "readiness.0001" in said
    assert asked                                       # it went on to do what was asked
