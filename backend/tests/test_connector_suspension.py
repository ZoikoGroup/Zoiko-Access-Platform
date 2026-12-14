"""When Zoiko suspends a connector, what it had in flight is not left behind (GHE-13 T-55,
DEV-602): nothing more is sent or asked, and each unfinished operation is on its clinic's work
queue for a person to settle."""
import datetime as dt
import uuid

import pytest

from foundation import dispatch
from foundation.cell_context import bind_context, tenant_transaction
from foundation.errors import ZoikoError
from foundation.timeutil import UTC, FixedClock
from modules.connector import api as connector
from modules.connector.models import ExternalOperation
from modules.workflow import api as workflow
from tests import test_connector_certification as base
from tests.test_partner_work import pump, queue
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

dev_login = base.dev_login
partner = base.partner
world = base.world
CLOCK = FixedClock(dt.datetime(2026, 11, 10, 9, 0, tzinfo=UTC))


@pytest.fixture(autouse=True)
def queue_listens():
    saved = dispatch.subscriptions()
    dispatch.clear_subscriptions()
    workflow.register_subscribers()
    yield
    dispatch.clear_subscriptions()
    for s in saved:
        dispatch.subscribe(s.consumer, s.prefix, s.handler)


def ask(clinic, key, state="pending"):
    actor = clinic.person("R10")
    decision = clinic.ask(actor, "write:partner", "INTEGRATION",
                          organization_public_id=clinic.org)
    with tenant_transaction(clinic.ctx):
        op = connector.request_operation(
            connector_key=key, operation_type="booking.confirm", subject_ref=uuid.uuid4().hex[:12],
            organization_ref=clinic.org, idempotency_key=uuid.uuid4().hex, request={},
            requested_by_ref=actor, decision=decision, clock=CLOCK)
        ExternalOperation.objects.filter(public_id=op["public_id"]).update(state=state)
    return op["public_id"]


def work(clinic):
    with bind_context(clinic.ctx):
        connector.send_due(clock=CLOCK)
        connector.reconcile_due(clock=CLOCK)
    pump()


def states(clinic):
    with tenant_transaction(clinic.ctx):
        return {o.public_id: (o.state, o.last_code) for o in ExternalOperation.objects.all()}


def suspend(world):
    base.take_live(world)
    assert base.step(world, "suspend", "iyer", note="wrong patients matched").status_code == 200


def test_unfinished_operations_go_to_the_clinics_queue(world, partner):
    clinic = World()
    refs = [ask(clinic, "acme-booking", s) for s in ("pending", "accepted", "unknown")]
    done = ask(clinic, "acme-booking", "withdrawn")
    suspend(world)
    work(clinic)
    after = states(clinic)
    assert {after[r] for r in refs} == {("dead", "connector_suspended")}
    assert after[done][0] == "withdrawn"
    assert sorted(i["subject_ref"] for i in queue(clinic)) == sorted(refs)
    work(clinic)
    assert len(queue(clinic)) == 3                          # once each


def test_it_is_not_sent_again_but_a_person_can_settle_it(world, partner):
    clinic = World()
    ref = ask(clinic, "acme-booking")
    suspend(world)
    work(clinic)
    with tenant_transaction(clinic.ctx), pytest.raises(ZoikoError):
        connector.redrive(operation_ref=ref, actor_ref="manager1")
    with tenant_transaction(clinic.ctx):
        connector.resolve_by_hand(operation_ref=ref, outcome="rejected",
            checked_by="phone", reference="T-100", actor_ref="manager1")
    pump()
    assert queue(clinic) == []


def test_a_live_connector_and_the_pretend_partner_are_left_alone(world, partner):
    clinic = World()
    live = ask(clinic, "acme-booking", "accepted")
    pretend = ask(clinic, "simulator")
    base.take_live(world)
    work(clinic)
    assert states(clinic)[live][1] != "connector_suspended"
    assert states(clinic)[pretend][0] != "dead" and queue(clinic) == []


def test_one_that_changed_after_going_live_is_sent_nothing(world, partner):
    """GHE-13 T-48 (DEV-614): queued work goes to the clinic until it is certified again."""
    clinic = World()
    ref = ask(clinic, "acme-booking")
    base.take_live(world)
    partner.profile_version = "2"
    work(clinic)
    assert states(clinic)[ref] == ("dead", "connector_changed")
    assert [i["subject_ref"] for i in queue(clinic)] == [ref]
    with tenant_transaction(clinic.ctx), pytest.raises(ZoikoError):
        connector.redrive(operation_ref=ref, actor_ref="manager1")
