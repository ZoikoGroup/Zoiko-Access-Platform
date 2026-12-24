"""A restore must not revert to obsolete permissions (GHE-04 AT-32, DEV-756): the drill counts
role grants and logins, in force and withdrawn, on the live system and on the restored copy, and
names anything the copy brings back. The access rules and signed packs must match too."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.readiness.api import restore_check
from modules.trust import api as trust
from modules.trust.models import RoleAssignment
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def counts(w):
    with tenant_transaction(w.ctx):
        return restore_check.permission_state()


def test_the_counts_follow_a_withdrawn_grant_and_a_stopped_login():
    w = World()
    a, b = w.person("R02"), w.person("R02")
    before = counts(w)
    assert before["grants_in_force"] == 2 and before["grants_withdrawn"] == 0
    with tenant_transaction(w.ctx):
        grant = RoleAssignment.objects.get(actor__public_id=a)
        trust.end_assignment(grant.public_id, reason="left", by="system")
        trust.set_actor_status(b, trust.Status.SUSPENDED, by="system")
    after = counts(w)
    assert after["grants_in_force"] == 1 and after["grants_withdrawn"] == 1
    assert after["logins_stopped"] == before["logins_stopped"] + 1


def test_an_identical_copy_has_nothing_to_report():
    w = World()
    w.person("R02")
    state = counts(w)
    assert restore_check.permission_regressions(state, dict(state)) == []


def test_a_copy_that_brings_back_a_withdrawn_grant_or_login_is_named():
    w = World()
    a, b = w.person("R02"), w.person("R02")
    old_copy = counts(w)                                  # the backup, taken before the change
    with tenant_transaction(w.ctx):
        trust.end_assignment(RoleAssignment.objects.get(actor__public_id=a).public_id,
                             reason="left", by="system")
        trust.set_actor_status(b, trust.Status.SUSPENDED, by="system")
    live = counts(w)
    found = restore_check.permission_regressions(live, old_copy)
    assert "1 role grant(s) withdrawn on the live system are in force again" in found
    assert "1 suspended or closed login(s) are active again" in found
    assert "the restored copy holds more role grants in force than the live system" in found
    assert restore_check.permission_regressions(old_copy, live) == []   # the other way is fine


def test_the_policy_fingerprint_is_stable_and_a_difference_is_named():
    one = restore_check.policy_fingerprint()
    assert one == restore_check.policy_fingerprint() and len(one) == 64
    assert restore_check.policy_problem(one, one) == []
    assert restore_check.policy_problem(one, "0" * 64) == [
        "the access rules or signed country packs differ from the live system"]


def test_the_drill_script_uses_the_same_words():
    import importlib.util
    import pathlib

    path = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "recovery_drill.py"
    spec = importlib.util.spec_from_file_location("recovery_drill", path)
    assert spec is not None and spec.loader is not None
    drill = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(drill)
    live = {"grants_in_force": 1, "grants_withdrawn": 2, "logins_active": 3, "logins_stopped": 1}
    old = {"grants_in_force": 3, "grants_withdrawn": 0, "logins_active": 4, "logins_stopped": 0}
    same = restore_check.permission_regressions(live, old)
    assert drill.permission_regressions(live, old) == same
    assert drill.permission_regressions(live, live) == []
