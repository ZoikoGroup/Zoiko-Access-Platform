# ruff: noqa: F811
"""A late partner message never undoes a newer one: source versions (GHE-13 T-37, DEV-746)."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.orchestration.models import WorkflowInstance
from tests.test_orchestration import current
from tests.test_orchestration import p as p  # noqa: F401
from tests.test_partner_workflow import (  # noqa: F401
    PROGRESS,
    UNKNOWN,
    deliver,
    held,
    lab,
    ready,
    say,
    wired,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def newest(p, inst):
    with tenant_transaction(p.clinic.ctx):
        return WorkflowInstance.objects.get(public_id=inst["public_id"]).source_version


def test_a_newer_version_is_used_and_remembered(p):
    inst, c = ready(p), lab(p)
    _, first = say(c, delivery="delivery-0001", workflow=inst["public_id"], state="accepted",
                   source_version=3)
    deliver()
    assert held(p, first["id"]) == ("received", "") and newest(p, inst) == 3
    _, second = say(c, delivery="delivery-0002", workflow=inst["public_id"], state="in_progress",
                    source_version=7)
    deliver()
    assert held(p, second["id"]) == ("received", "") and newest(p, inst) == 7
    assert current(p, inst)["state"] == "in_progress"


def test_a_late_older_version_is_held_and_changes_nothing(p):
    inst, c = ready(p), lab(p)
    say(c, delivery="delivery-0001", workflow=inst["public_id"], state="in_progress",
        source_version=7)
    deliver()
    _, late = say(c, delivery="delivery-0002", workflow=inst["public_id"], state="accepted",
                  source_version=5)
    deliver()
    assert held(p, late["id"]) == ("quarantined", "workflow_source_old")
    assert newest(p, inst) == 7 and current(p, inst)["state"] == "in_progress"


def test_the_same_version_again_is_held_even_under_a_new_delivery(p):
    inst, c = ready(p), lab(p)
    say(c, delivery="delivery-0001", workflow=inst["public_id"], state="accepted",
        source_version=4)
    deliver()
    _, again = say(c, delivery="delivery-0002", workflow=inst["public_id"], state="in_progress",
                   source_version=4)
    deliver()
    assert held(p, again["id"]) == ("quarantined", "workflow_source_old")
    assert current(p, inst)["state"] == "accepted"


def test_once_versions_are_named_a_message_without_one_is_held(p):
    inst, c = ready(p), lab(p)
    say(c, delivery="delivery-0001", workflow=inst["public_id"], state="accepted",
        source_version=2)
    deliver()
    _, bare = say(c, delivery="delivery-0002", workflow=inst["public_id"], state="in_progress")
    deliver()
    assert held(p, bare["id"]) == ("quarantined", "workflow_source_missing")
    assert current(p, inst)["state"] == "accepted"


def test_messages_that_never_carry_a_version_work_as_before(p):
    inst, c = ready(p), lab(p)
    _, one = say(c, delivery="delivery-0001", workflow=inst["public_id"], state="in_progress")
    deliver()
    assert held(p, one["id"]) == ("received", "") and newest(p, inst) == 0
    assert current(p, inst)["state"] == "in_progress"


@pytest.mark.parametrize("bad", [0, -1, "3", True, 2.5, 2_147_483_648])
def test_a_version_that_is_not_a_whole_positive_number_is_held(p, bad):
    inst, c = ready(p), lab(p)
    _, row = say(c, workflow=inst["public_id"], state="accepted", source_version=bad)
    deliver()
    assert held(p, row["id"]) == ("quarantined", "workflow_unreadable")
    assert newest(p, inst) == 0


def test_outcome_unknown_follows_the_same_rule(p):
    inst, c = ready(p), lab(p)
    say(c, delivery="delivery-0001", workflow=inst["public_id"], state="accepted",
        source_version=9)
    deliver()
    _, late = say(c, kind=UNKNOWN, delivery="delivery-0002", workflow=inst["public_id"],
                  source_version=8)
    deliver()
    assert held(p, late["id"]) == ("quarantined", "workflow_source_old")
    assert current(p, inst)["overlay"] != "reconciling"
