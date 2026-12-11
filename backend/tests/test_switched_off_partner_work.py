# ruff: noqa: F811  (pytest fixtures imported from another test module are named as arguments)
"""T-55 (DEV-607): when a person switches a partner off, what it still had in flight stays tracked
and assigned. Each held operation is marked once, says so in its history, and becomes "Settle a
partner operation" work for the clinic. Someone may settle it by hand (never claiming it was the
partner's word); a settled one is final, so it is never sent if the partner comes back."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.connector import api as connector
from modules.workflow import api as workflow
from tests.test_bookingflow import Flow
from tests.test_connector_certification import step, take_live
from tests.test_emergency_number import set_country
from tests.test_packs import signed
from tests.test_partner_pack_gate import choose, with_partner_booking
from tests.test_suspended_partner_queue import (  # noqa: F401 - fixtures
    dev_login,
    partner,
    world,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def booking_flow_and_queue_listen():
    from foundation import dispatch
    from modules.bookingflow import api as bookingflow

    saved = dispatch.subscriptions()
    dispatch.clear_subscriptions()
    bookingflow.register_subscribers()
    workflow.register_subscribers()
    yield
    dispatch.clear_subscriptions()
    for s in saved:
        dispatch.subscribe(s.consumer, s.prefix, s.handler)


def _queue(flow):
    with tenant_transaction(flow.ctx):
        return [i for i in workflow.list_items(flow.org) if i["kind"] == "settle_partner_op"]


def _held_one(world, partner):
    flow = Flow(system="")
    set_country(world, flow.web, "GB")
    signed(world, manifest=with_partner_booking())
    take_live(world)
    assert choose(flow, "acme-booking").status_code == 200
    booking = flow.request(0)
    assert flow.ask(booking).status_code in (200, 202)
    flow.pump()
    assert [op["state"] for op in flow.operations(booking)] == ["pending"]
    assert _queue(flow) == []                                   # nothing to settle yet
    assert step(world, "suspend", "noor", note="failed a security retest").status_code == 200
    with tenant_transaction(flow.ctx):
        assert connector.hold_switched_off() == 1
        assert connector.hold_switched_off() == 0                # marked once
    flow.pump()
    return flow, flow.operations(booking)[0]


def test_work_in_flight_when_a_partner_is_switched_off_goes_to_the_clinic(world, partner):
    flow, op = _held_one(world, partner)
    assert op["state"] == "pending" and op["held"] is True
    assert [i["subject_ref"] for i in _queue(flow)] == [op["public_id"]]
    with tenant_transaction(flow.ctx):
        history = connector.operation_history(op["public_id"])
    assert history["chain_ok"] is True and history["events"][-1]["event_type"] == "held"
    flow.pump()
    assert len(_queue(flow)) == 1                               # delivered twice, opened once
    assert partner.calls == 0                                   # nothing was sent


def test_settling_a_held_operation_by_hand_closes_the_work_and_it_is_never_sent(world, partner):
    flow, op = _held_one(world, partner)
    with tenant_transaction(flow.ctx):
        done = connector.resolve_by_hand(operation_ref=op["public_id"], outcome="rejected",
                                         actor_ref="desk")
        assert done["state"] == "rejected" and done["held"] is False
        assert done["source_confirmed"] is False          # a person's word, not the partner's
    flow.pump()
    assert _queue(flow) == []
    assert step(world, "live", "tess").status_code in (200, 409)   # even if it came back
    flow.work(minutes=30)
    assert partner.calls == 0


def test_a_live_partner_holds_nothing(world, partner):
    flow = Flow(system="")
    set_country(world, flow.web, "GB")
    signed(world, manifest=with_partner_booking())
    take_live(world)
    assert choose(flow, "acme-booking").status_code == 200
    booking = flow.request(0)
    assert flow.ask(booking).status_code in (200, 202)
    flow.pump()
    with tenant_transaction(flow.ctx):
        assert connector.hold_switched_off() == 0
    assert flow.operations(booking)[0]["held"] is False
