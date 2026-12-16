# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""A journey whose owner can no longer act moves to a deputy (GHE-12 WF-T42, DEV-618)."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.orchestration import api as orchestration
from modules.trust import api as trust
from tests.test_orchestration import current, define, escalations, fetch, started
from tests.test_workflow_integrity import p, switched_on  # noqa: F401 - fixtures

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def adopt(p):
    with tenant_transaction(p.clinic.ctx):
        return orchestration.adopt_ownerless()


def leave(p, actor):
    with tenant_transaction(p.clinic.ctx):
        trust.set_actor_status(actor, trust.Status.SUSPENDED, by=p.boss_id)


def test_the_journey_of_somebody_who_left_goes_to_whoever_published_it(p):
    define(p)
    inst = started(p, owner=p.ops2_id)
    assert adopt(p) == 0 and current(p, inst)["owner"] == p.ops2_id
    leave(p, p.ops2_id)
    assert adopt(p) == 1
    now = fetch(p, inst)
    assert now["instance"]["owner"] == p.boss_id and now["instance"]["overlay"] == "at_risk"
    assert now["replay"]["ok"] is True
    [step] = [s for s in now["steps"] if s["kind"] == "owner"]
    assert step["actor"] == "system" and step["note"] == p.boss_id
    [esc] = escalations(p)
    assert esc["owner"] == p.boss_id and esc["reason"] == "owner_left"
    assert adopt(p) == 0 and len(escalations(p)) == 1       # once is enough


def test_another_administrator_takes_over_when_the_publisher_is_gone_too(p):
    define(p)
    inst = started(p, owner=p.ops2_id)
    leave(p, p.ops2_id)
    with tenant_transaction(p.clinic.ctx):
        trust.set_actor_status(p.boss_id, trust.Status.SUSPENDED, by=p.ops2_id)
        others = trust.actors_with_role(p.clinic.org, "R13")
    assert others and adopt(p) == 1
    with tenant_transaction(p.clinic.ctx):
        owner = orchestration.list_instances(p.clinic.org)[0]["owner"]
    assert owner in others and owner != p.boss_id and inst["owner"] == p.ops2_id


def test_with_no_administrator_left_it_stays_and_is_still_flagged(p):
    define(p)
    started(p, owner=p.ops2_id)
    leave(p, p.ops2_id)
    with tenant_transaction(p.clinic.ctx):
        for admin in trust.actors_with_role(p.clinic.org, "R13"):
            trust.set_actor_status(admin, trust.Status.SUSPENDED, by=p.ops2_id)
    assert adopt(p) == 0
    with tenant_transaction(p.clinic.ctx):
        [row] = orchestration.list_instances(p.clinic.org)
        assert row["owner"] == p.ops2_id and row["owner_inactive"] is True
