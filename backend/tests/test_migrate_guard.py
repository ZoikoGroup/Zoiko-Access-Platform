"""A backwards `migrate` is refused outside development (GHE-20 F-06, DEV-865)."""
import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.management.commands.migrate import Command as DjangoMigrate

from foundation.management.commands.migrate import backwards_steps

pytestmark = pytest.mark.django_db(transaction=True)


def newest_and_previous(app="trust"):
    """The app's newest migration and the one before it, read from disk: new migrations land
    all the time, so the tests never name one."""
    from django.db.migrations.loader import MigrationLoader

    loader = MigrationLoader(None, ignore_no_migrations=True)
    (leaf,) = loader.graph.leaf_nodes(app)
    # A merge migration has two parents: going back to the newer one undoes only the merge.
    parent = max(p for p in loader.graph.node_map[leaf].parents if p[0] == app)
    return leaf[1], parent[1]


@pytest.fixture
def ran(monkeypatch):
    """Django's own migrate, replaced so nothing is really unapplied in the shared test database."""
    calls: list[tuple] = []
    monkeypatch.setattr(DjangoMigrate, "handle", lambda self, *a, **kw: calls.append(a))
    return calls


def test_a_forwards_plan_has_no_backwards_steps():
    assert backwards_steps("default", None, None) == []
    assert backwards_steps("default", "trust", None) == []
    newest, _ = newest_and_previous()
    assert backwards_steps("default", "trust", newest) == []        # already there


def test_a_backwards_plan_names_what_it_would_undo():
    newest, previous = newest_and_previous()
    assert backwards_steps("default", "trust", previous) == [f"trust.{newest}"]


def test_backwards_is_refused_outside_development(settings, ran):
    settings.DEBUG = False
    newest, previous = newest_and_previous()
    with pytest.raises(CommandError, match=rf"unapply 1 migration\(s\) \(trust.{newest}"):
        call_command("migrate", "trust", previous, stdout=io.StringIO())
    with pytest.raises(CommandError):
        call_command("migrate", "trust", previous, allow_backwards="short", stdout=io.StringIO())
    assert ran == []


def test_a_stated_reason_lets_it_run_and_is_printed(settings, ran):
    settings.DEBUG = False
    out = io.StringIO()
    call_command("migrate", "trust", newest_and_previous()[1],
                 allow_backwards="Merge renamed the migration",
                 stdout=out)
    assert len(ran) == 1 and "Reason given: Merge renamed the migration" in out.getvalue()


def test_development_and_forwards_plans_are_untouched(settings, ran):
    settings.DEBUG = True
    call_command("migrate", "trust", newest_and_previous()[1], stdout=io.StringIO())
    settings.DEBUG = False
    call_command("migrate", stdout=io.StringIO())
    assert len(ran) == 2
