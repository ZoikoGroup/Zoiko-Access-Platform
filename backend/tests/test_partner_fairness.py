# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""GHE-18 C-02 (DEV-639): one partner's queue stopping never stops the others, and what it has
waiting is shown to staff.

Before this, a worker pass took the oldest due work first and only then left out a stopped
partner's: a partner with enough queued filled the whole pass, and nobody else was sent anything.
Webhooks had the same shape: a receiver that was down took every slot, each waiting its timeout.
"""
import datetime as dt
import json

import pytest

from foundation.cell_context import bind_context, tenant_transaction
from foundation.timeutil import FixedClock
from modules.connector import adapters, circuit
from modules.connector import api as connector
from modules.integration import services
from tests.test_connector_circuit import (  # noqa: F401 - fakes, staff_login, world: fixtures
    T0,
    ask,
    fakes,
    market_open,
    staff_login,
    world,
)
from tests.test_webhooks import (
    URL,
    active,
    deliveries,
    happen,
    p,  # noqa: F401 - a fixture
    send,
)

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures("rls_probe", "market_open")]   # the market allows bookings


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
OTHER_URL = "https://other-partner.example.org/hooks/zoiko"


def states(world, ops):
    with tenant_transaction(world.ctx):
        return [connector.get_operation(op["public_id"])["state"] for op in ops]


# ------------------------------------------------------------------ partner connectors
def test_a_stopped_partners_backlog_never_starves_the_others(world, fakes):
    clock = FixedClock(T0)
    stuck = [ask(world, "alpha", clock) for _ in range(15)]          # queued first: the oldest
    with bind_context(world.ctx):
        circuit.halt("alpha", "unsupported")
    later = FixedClock(T0 + dt.timedelta(minutes=1))
    others = [ask(world, "beta", later) for _ in range(3)]
    with bind_context(world.ctx):
        sent = connector.send_due(clock=later, limit=2)              # the old window: 10 rows
    assert sent == 2 and fakes["alpha"].calls == 0
    with bind_context(world.ctx):
        connector.send_due(clock=later, limit=2)
    assert states(world, others) == ["confirmed"] * 3                # the others carried on
    assert set(states(world, stuck)) == {"pending"}                  # the stopped one waits
    with tenant_transaction(world.ctx):
        waiting = {b["connector_key"]: b for b in connector.backlog()}
    assert waiting["alpha"]["waiting"] == 15 and "beta" not in waiting
    assert dt.datetime.fromisoformat(waiting["alpha"]["waiting_since"])     # when it was queued


def test_a_partner_on_trial_takes_one_slot_and_the_rest_still_go(world, fakes):
    clock = FixedClock(T0)
    fakes["alpha"].mode = "down"
    for _ in range(12):
        ask(world, "alpha", clock)
    with bind_context(world.ctx):
        for _ in range(circuit.THRESHOLD):
            connector.send_due(clock=clock, limit=1)                 # alpha fails: circuit opens
    after = FixedClock(T0 + dt.timedelta(days=1))                    # cool-down over: on trial
    others = [ask(world, "beta", after) for _ in range(3)]
    calls_before = fakes["alpha"].calls
    with bind_context(world.ctx):
        connector.send_due(clock=after, limit=4)
    assert fakes["alpha"].calls - calls_before <= 1                  # one trial call only
    assert states(world, others) == ["confirmed"] * 3


def test_staff_see_the_backlog_with_the_circuits(staff_login):
    from modules.connector.simulator import simulator
    from tests.test_bookingflow import Flow

    adapters.clear()
    simulator.reset()
    adapters.register(simulator)
    try:
        flow = Flow()
        shown = json.loads(flow.web.get("staff/connector/circuits", subject="desk").content)
        assert shown["backlog"] == [] and "circuits" in shown
    finally:
        adapters.clear()


# ------------------------------------------------------------------ webhook receivers
class TwoReceivers:
    """Two partner servers; the one at `down` answers 503 to everything but the challenge."""

    def __init__(self):
        self.down = ""
        self.calls = []

    def __call__(self, url, headers, body, timeout):
        self.calls.append(url)
        payload = json.loads(body)
        if payload.get("type") == "webhook.ping.v1":
            return 200, json.dumps({"challenge": payload["challenge"]}).encode()
        return (503 if url == self.down else 200), b""


def test_a_receiver_that_is_down_is_tried_once_a_pass_and_the_other_still_gets_its_events(
        p, monkeypatch):
    fake = TwoReceivers()
    monkeypatch.setattr(services, "http_post", fake)
    active(p, label="Down one", url=URL)
    active(p, label="Working one", url=OTHER_URL)
    fake.down = URL
    for n in range(15):
        happen(p, ref=f"ev{n:02d}")
    fake.calls.clear()
    counts = send(p, fake, limit=50)
    assert fake.calls.count(URL) == 1                                 # not 25 timeouts in a row
    assert fake.calls.count(OTHER_URL) == services.PER_ENDPOINT
    assert counts["delivered"] == services.PER_ENDPOINT
    send(p, fake, limit=50)
    assert len(deliveries(p, "delivered")) == 15                 # the working one: all of it
