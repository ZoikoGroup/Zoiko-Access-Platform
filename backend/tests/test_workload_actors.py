"""GHE-06 AT-05 (DEV-673): a workload token used as a human proxy. A partner or service workload
is an integration principal, never a person. A partner's key speaks only through signed messages
within its scopes (test_partner_events.py, DEV-393) and never takes a person's workflow step
(orchestration/partners.py, DEV-499). Here: a workload actor holds only the partner and
integration roles, is never a guardian and never approves a guardian grant, and is never a
patient's own login, so whatever token it uses it cannot act as or for a person."""
import pytest

from foundation.cell_context import tenant_transaction
from foundation.errors import ZoikoError
from modules.trust import api as trust
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

HUMAN_ROLES = ("R01", "R02", "R03", "R04", "R07", "R08", "R11", "R12", "R13")


@pytest.fixture
def world():
    return World()


def workload(world, subject="svc1"):
    with tenant_transaction(world.ctx):
        return trust.register_actor(actor_type=trust.ActorType.WORKLOAD, issuer="idp",
                                    subject=subject).public_id


def refused(call, fields=("workload",)):
    with pytest.raises(ZoikoError) as e:
        call()
    assert e.value.fields == fields


@pytest.mark.parametrize("role", HUMAN_ROLES)
def test_a_workload_holds_no_persons_role(world, role):
    bot = workload(world)
    with tenant_transaction(world.ctx):
        with pytest.raises(ZoikoError):
            trust.assign_role(actor_public_id=bot, organization_public_id=world.org,
                              role_code=role, by="system")
        assert trust.active_roles(bot) == []


@pytest.mark.parametrize("role", ("R05", "R10"))
def test_a_workload_keeps_its_partner_and_integration_roles(world, role):
    bot = workload(world)
    with tenant_transaction(world.ctx):
        trust.assign_role(actor_public_id=bot, organization_public_id=world.org,
                          role_code=role, by="system")
        assert [r for r, _ in trust.active_roles(bot)] == [role]


def test_a_workload_is_nobodys_guardian_and_approves_no_grant(world):
    bot = workload(world)
    staff = world.person("R04")
    with tenant_transaction(world.ctx):
        child = trust.create_person().public_id
        refused(lambda: trust.propose_proxy_grant(
            delegate_public_id=bot, person_public_id=child, relationship_type="parent",
            by="system"))
        parent = trust.register_actor(actor_type=trust.ActorType.PROXY, issuer="idp",
                                      subject="parent1").public_id
        grant = trust.propose_proxy_grant(delegate_public_id=parent, person_public_id=child,
                                          relationship_type="parent", by="system")
        refused(lambda: trust.approve_proxy_grant(grant.public_id, bot))
        assert trust.approve_proxy_grant(grant.public_id, staff).status == "active"


def test_a_workload_is_never_a_patients_own_login(world):
    bot = workload(world)
    with tenant_transaction(world.ctx):
        person = trust.create_person().public_id
        with pytest.raises(ZoikoError):
            trust.link_person_to_actor(person, bot, by="system")
        assert trust.reachable_persons(bot) == []
