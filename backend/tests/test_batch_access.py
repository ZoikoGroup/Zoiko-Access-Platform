"""Filtering a list asks about all its patients at once (DEV-576): the same answers, the same stored
decision and audit event for every patient, in a number of database queries that does not grow with
the length of the list."""
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from foundation.cell_context import bind_context, tenant_transaction
from modules.evidence.api import verify_chain
from modules.evidence.models import AuditEvent
from modules.policy.api import Reason, allowed_among, decide, decide_each
from modules.policy.models import AccessDecision
from modules.trust import api as trust
from tests.conftest import as_app_role
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture
def world():
    return World()


def patients(world, count, at=None):
    """Patients connected to a clinic site (or to none, with at="")."""
    refs = []
    with tenant_transaction(world.ctx):
        for _ in range(count):
            ref = trust.create_person().public_id
            if at != "":
                trust.link_person_to_site(ref, at or world.org, "booking")
            refs.append(ref)
    return refs


def stored(world):
    with tenant_transaction(world.ctx):
        return list(AccessDecision.objects.order_by("created_at", "id")), list(
            AuditEvent.objects.filter(action="access.decide").order_by("chain_seq"))


def among(world, actor, refs, operation="read:person", purpose="OPERATIONS", **kwargs):
    kwargs.setdefault("organization_public_id", world.org)
    with bind_context(world.ctx):
        return allowed_among(actor_public_id=actor, operation=operation, purpose_code=purpose,
                             subject_refs=refs, **kwargs)


def test_only_the_patients_of_this_site_are_let_through_and_each_is_recorded(world):
    ops = world.person("R04")
    here, elsewhere, nowhere = (patients(world, 2), patients(world, 1, at=world.other_org),
                                patients(world, 1, at=""))
    asked = here + elsewhere + nowhere + ["nobody-here"]
    assert among(world, ops, asked) == set(here)
    decisions, events = stored(world)
    assert [d.subject_ref for d in decisions] == asked
    assert [d.allowed for d in decisions] == [True, True, False, False, False]
    assert {d.reason_code for d in decisions[2:]} == {Reason.RELATIONSHIP_UNVERIFIED.value}
    assert [e.object_ref for e in events] == [d.public_id for d in decisions]
    assert [e.outcome for e in events] == ["allowed", "allowed", "denied", "denied", "denied"]
    with tenant_transaction(world.ctx):
        assert verify_chain().ok


def test_the_same_answers_as_asking_one_at_a_time(world):
    ops, doctor = world.person("R04"), world.person("R03")
    mine, theirs = patients(world, 2), patients(world, 2, at=world.other_org)
    with tenant_transaction(world.ctx):
        trust.start_care_relationship(
            actor_public_id=doctor, person_public_id=mine[0],
            basis=trust.CareBasis.APPOINTMENT, organization_ref=world.org, by="system")
    asked = mine + theirs
    for actor, purpose, org in ((ops, "OPERATIONS", world.org), (doctor, "DIRECT_CARE", None),
                                (ops, "PAYMENT_COVERAGE", world.org),
                                ("nobody", "OPERATIONS", world.org)):
        with tenant_transaction(world.ctx):
            kwargs: dict[str, Any] = {"actor_public_id": actor, "operation": "read:person",
                      "purpose_code": purpose, "organization_public_id": org}
            singly = [decide(subject_ref=ref, **kwargs) for ref in asked]
            together = decide_each(subject_refs=asked, **kwargs)
        assert [(d.allowed, d.reason, d.role_code) for d in together] == [
            (d.allowed, d.reason, d.role_code) for d in singly]
    assert among(world, doctor, asked, purpose="DIRECT_CARE",
                 organization_public_id=None) == {mine[0]}


def test_more_patients_do_not_mean_more_queries(world):
    ops = world.person("R04")

    def queries(refs):
        with CaptureQueriesContext(connection) as captured:
            assert among(world, ops, refs) == set(refs)
        return len(captured)

    assert queries(patients(world, 2)) == queries(patients(world, 20))


def test_it_works_with_the_rights_the_real_application_has(world):
    ops = world.person("R04")
    refs = patients(world, 3)
    with tenant_transaction(world.ctx):
        as_app_role()
        assert all(d.allowed for d in decide_each(
            actor_public_id=ops, operation="read:person", purpose_code="OPERATIONS",
            organization_public_id=world.org, subject_refs=refs))


def test_nothing_asked_nothing_recorded(world):
    assert among(world, world.person("R04"), []) == set()
    assert stored(world) == ([], [])


def test_it_refuses_to_run_inside_a_transaction_that_could_lose_the_record(world):
    ops, refs = world.person("R04"), patients(world, 1)
    with tenant_transaction(world.ctx), pytest.raises(RuntimeError):
        among(world, ops, refs)
