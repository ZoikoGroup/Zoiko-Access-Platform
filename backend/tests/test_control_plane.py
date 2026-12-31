"""Loss of the global control plane creates no new entitlements (GHE-04 AT-18, DEV-757)."""
import pytest

from foundation import control_plane
from foundation.cell_context import tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from modules.trust import api as trust
from modules.trust import support_access
from modules.trust.models import RoleAssignment
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture
def lost(settings):
    settings.ZOIKO_CONTROL_PLANE_LOST = "true"


def test_normal_when_not_declared_lost():
    assert control_plane.lost() is False
    s = control_plane.status()
    assert s["mode"] == "normal" and s["refused"] == []


def test_status_names_what_is_refused_when_lost(lost):
    s = control_plane.status()
    refused = s["refused"]
    assert s["lost"] and isinstance(refused, list)
    assert [r["kind"] for r in refused] == list(control_plane.KINDS)


def test_a_new_role_is_refused_and_nothing_is_written(lost):
    w = World()
    actor = w.person()
    with tenant_transaction(w.ctx):
        with pytest.raises(ZoikoError) as e:
            trust.assign_role(actor_public_id=actor, organization_public_id=w.org,
                              role_code="R02", by="system")
        assert e.value.code == ErrorCode.SERVICE_UNAVAILABLE
        assert RoleAssignment.objects.filter(actor__public_id=actor).count() == 0


def test_taking_access_away_still_works_when_lost(settings):
    w = World()
    a, b = w.person("R02"), w.person("R02")
    settings.ZOIKO_CONTROL_PLANE_LOST = "true"
    with tenant_transaction(w.ctx):
        grant = RoleAssignment.objects.get(actor__public_id=a)
        trust.end_assignment(grant.public_id, reason="left", by="system")
        trust.set_actor_status(b, trust.Status.SUSPENDED, by="system")
        assert RoleAssignment.objects.get(public_id=grant.public_id).status == trust.Status.ENDED


def test_existing_roles_stay_in_force_and_grants_resume_when_contact_returns(settings):
    w = World()
    w.person("R02")
    settings.ZOIKO_CONTROL_PLANE_LOST = "true"
    with tenant_transaction(w.ctx):
        assert RoleAssignment.objects.filter(status=trust.Status.ACTIVE).count() == 1
    settings.ZOIKO_CONTROL_PLANE_LOST = ""
    w.person("R02")


def test_approvals_ask_the_gate_first(lost):
    w = World()
    with tenant_transaction(w.ctx):
        with pytest.raises(ZoikoError) as e:
            support_access.decide("sag_none", approve=True, by="x")
        assert e.value.code == ErrorCode.SERVICE_UNAVAILABLE
        with pytest.raises(ZoikoError) as e2:             # a refusal is not an entitlement
            support_access.decide("sag_none", approve=False, by="x")
        assert e2.value.code != ErrorCode.SERVICE_UNAVAILABLE


def test_the_gate_rejects_an_unknown_kind():
    with pytest.raises(ValueError):
        control_plane.refuse_if_lost("something_else")
