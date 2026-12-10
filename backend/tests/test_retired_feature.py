"""GHE-08 AT35 (DEV-491): rolling back cannot quietly bring back a feature that was taken away. A
capability whose approved purpose was retired vetoes every release carrying it, old or new,
production or country, until a new statement is approved by another safety officer."""
import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from foundation.cell_context import tenant_transaction
from modules.safety import api as safety
from modules.safety.models import IntendedPurpose
from tests.test_readiness import (  # noqa: F401 - fixtures and helpers
    dev_login,
    release,
    show,
    sign_g3,
    world,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
VETO = "g3.retired_feature:vetoed"


def gate(rel):
    out = io.StringIO()
    call_command("release_gate", release=rel["release_ref"], build=rel["build"], stdout=out)
    return out.getvalue()


def retire(w, capability="booking"):
    with tenant_transaction(w.ctx):
        row = IntendedPurpose.objects.get(capability=capability, status="approved")
        safety.retire_purpose(row.public_id, actor_ref="iyer",
                              reason="Unsafe: double bookings reached patients")


def test_an_approved_release_cannot_be_rolled_back_to_once_its_feature_is_retired(world):  # noqa: F811
    old = release(world)                                  # carries booking
    sign_g3(world, old)
    assert "approved" in gate(old)
    retire(world)
    now = show(world, old)
    assert now["decision"] == "no_go" and VETO in now["blockers"]
    row = next(q for q in now["requirements"] if q["requirement"] == "retired_feature")
    assert row["reference"] == "retired: booking"
    with pytest.raises(CommandError, match="retired_feature"):
        gate(old)                                         # the rollback is refused


def test_a_release_without_the_retired_feature_is_not_held(world):  # noqa: F811
    retire(world)
    other = release(world, ref="rel-2026-11-2", caps=("messaging",))
    sign_g3(world, other)
    assert VETO not in show(world, other)["blockers"]
    assert show(world, other)["decision"] == "g3_ready"


def test_only_a_newly_approved_statement_brings_it_back(world):  # noqa: F811
    rel = release(world)
    sign_g3(world, rel)
    retire(world)
    with tenant_transaction(world.ctx):
        made = safety.propose(capability="booking",
                              statement="Booking with a check that the slot is still free.",
                              classification="administrative", intended_users="Clinic staff",
                              legal_manufacturer="", actor_ref="iyer")
    assert VETO in show(world, rel)["blockers"]           # a proposal alone changes nothing
    with tenant_transaction(world.ctx):
        safety.approve_purpose(made["public_id"], actor_ref="c1")
    now = show(world, rel)
    assert VETO not in now["blockers"] and now["decision"] == "g3_ready"


def test_a_withdrawn_proposal_that_was_never_approved_is_not_a_retired_feature(world):  # noqa: F811
    with tenant_transaction(world.ctx):
        made = safety.propose(capability="booking", statement="An idea we dropped before review.",
                              classification="administrative", intended_users="Clinic staff",
                              legal_manufacturer="", actor_ref="iyer")
        safety.retire_purpose(made["public_id"], actor_ref="iyer", reason="Dropped the idea")
        assert safety.retired_for(["booking"]) == []
