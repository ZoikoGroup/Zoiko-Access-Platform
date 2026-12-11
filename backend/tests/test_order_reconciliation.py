# ruff: noqa: F811  (pytest fixtures imported from test_exchange are named as arguments)
"""T-35 / T-36 (DEV-609): a lab order sent to the lab's own system is never sent twice by
accident, and one that is no longer wanted is never sent at all.

A lost answer makes the order "unknown": the worker does not send it again, it asks the lab's
system, which finds the order it already has and the status is taken from that answer (one order,
not two). An order that never arrived is sent again only to a system that honours our key. If the
patient withdraws or the clinic cancels before it was sent, it is cancelled and no worker sends it;
one that may already have arrived is left for reconciliation, never "taken back".
"""
import datetime as dt

import pytest

from foundation.cell_context import bind_context, tenant_transaction
from foundation.timeutil import UTC, FixedClock
from modules.connector import adapters
from modules.connector import api as connector
from modules.connector.models import ExternalOperation
from modules.connector.simulator import simulator
from tests.test_exchange import (
    _lab_uses_simulator,
    _orders,
    agree,
    dev_login,  # noqa: F401 - a fixture
    give_profile,
    made,
    world,  # noqa: F401 - a fixture
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def lab_system():
    adapters.clear()
    simulator.reset()
    adapters.register(simulator)
    yield simulator
    adapters.clear()


def _ordered(clinic, lab, sim=None):
    """The patient agrees, so the coded order is queued for the lab's system."""
    _lab_uses_simulator(lab)
    give_profile(clinic)
    request_id = made(clinic, lab, consent=False, order_code="26604007")
    assert agree(clinic, request_id).status_code == 200
    (op,) = _orders(clinic, request_id)
    if sim:
        with tenant_transaction(clinic.clinic.ctx):
            row = ExternalOperation.objects.get(public_id=op["public_id"])
            row.request = {**row.request, "sim": sim}
            row.save(update_fields=["request"])
    return request_id, op["public_id"]


def _work(clinic, minutes=0):
    clock = FixedClock(dt.datetime.now(UTC) + dt.timedelta(minutes=minutes + 1))
    with bind_context(clinic.clinic.ctx):
        connector.send_due(clock=clock)
        connector.reconcile_due(clock=clock)


def _state(clinic, request_id):
    (op,) = _orders(clinic, request_id)
    return op["state"]


def _submits(key=None):
    return [k for what, k in simulator.calls if what == "submit" and (key is None or k == key)]


def test_a_lost_answer_is_asked_about_never_sent_again(world):
    _, clinic, lab = world
    request_id, _ = _ordered(clinic, lab, sim="timeout")
    _work(clinic)                                   # sent; the answer is lost
    assert _state(clinic, request_id) == "unknown"
    _work(clinic, minutes=5)                        # the lab's system is asked, not sent again
    assert _state(clinic, request_id) == "confirmed"
    assert len(_submits()) == 1                     # one order at the lab, not two
    assert ("query", _submits()[0]) in simulator.calls


def test_an_order_that_never_arrived_goes_again_only_with_the_same_key(world):
    _, clinic, lab = world
    request_id, _ = _ordered(clinic, lab, sim="timeout_lost")
    _work(clinic)
    assert _state(clinic, request_id) == "unknown"
    for minutes in (5, 10, 15):
        _work(clinic, minutes=minutes)
    assert _state(clinic, request_id) == "confirmed"
    keys = _submits()
    assert len(keys) == 2 and keys[0] == keys[1]    # resent with OUR key: the lab dedupes it


def test_withdrawing_before_it_was_sent_cancels_it(world):
    _, clinic, lab = world
    request_id, _ = _ordered(clinic, lab)
    assert agree(clinic, request_id, step="withdraw").status_code == 200
    (op,) = _orders(clinic, request_id)
    assert (op["state"], op["last_code"]) == ("cancelled", "consent_withdrawn")
    _work(clinic, minutes=30)
    assert _submits() == []                         # the lab's system never got it
    with tenant_transaction(clinic.clinic.ctx):
        steps = connector.operation_history(op["public_id"])
    assert steps["chain_ok"] and steps["events"][-1]["event_type"] == "cancelled"


def test_cancelling_the_request_before_it_was_sent_cancels_it(world):
    _, clinic, lab = world
    request_id, _ = _ordered(clinic, lab)
    assert clinic.post(f"exchange/requests/{request_id}/cancel", {}, subject="ops").status_code \
        == 200
    assert _state(clinic, request_id) == "cancelled"
    _work(clinic, minutes=30)
    assert _submits() == []


def test_one_that_may_have_arrived_is_never_taken_back(world):
    _, clinic, lab = world
    request_id, _ = _ordered(clinic, lab, sim="timeout")
    _work(clinic)
    assert _state(clinic, request_id) == "unknown"
    assert agree(clinic, request_id, step="withdraw").status_code == 200
    assert _state(clinic, request_id) == "unknown"  # left to reconciliation, not cancelled
    _work(clinic, minutes=5)
    assert _state(clinic, request_id) == "confirmed" and len(_submits()) == 1
