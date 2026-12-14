"""DEV-482 (GHE-08 AT34): suspending a partner stops what was already queued for it, not only new
requests. Its queued operations are never sent; each goes to its clinic as needing a person
(DEV-602)."""
import pytest

from foundation import dispatch
from modules.bookingflow import api as bookingflow
from modules.connector import adapters
from modules.connector.simulator import simulator
from tests.test_bookingflow import Flow
from tests.test_connector_certification import step, take_live
from tests.test_emergency_number import set_country
from tests.test_packs import signed
from tests.test_partner_pack_gate import RealPartner, choose, with_partner_booking

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


class CountingPartner(RealPartner):
    def __init__(self):
        self.calls = 0

    def submit(self, operation):
        self.calls += 1
        return super().submit(operation)


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture(autouse=True)
def only_the_booking_flow_listens():
    saved = dispatch.subscriptions()
    dispatch.clear_subscriptions()
    bookingflow.register_subscribers()
    yield
    dispatch.clear_subscriptions()
    for s in saved:
        dispatch.subscribe(s.consumer, s.prefix, s.handler)


@pytest.fixture
def partner():
    adapters.clear()
    simulator.reset()
    adapters.register(simulator)
    real = CountingPartner()
    adapters.register(real)
    yield real
    adapters.clear()


@pytest.fixture
def world():
    from tests.test_platform import Platform

    w = Platform()
    for subject, role in (("sam", "R11"), ("tess", "R11"), ("iyer", "R12"), ("noor", "R12")):
        w.staff(subject, role)
    return w


def states(flow, booking):
    return [op["state"] for op in flow.operations(booking)]


def test_a_suspended_partner_gets_nothing_that_was_already_queued(world, partner):
    flow = Flow(system="")
    set_country(world, flow.web, "GB")
    signed(world, manifest=with_partner_booking())
    take_live(world)
    assert choose(flow, "acme-booking").status_code == 200

    first = flow.request(0)                       # while live: it goes to the partner
    assert flow.ask(first).status_code in (200, 202)
    flow.pump()
    flow.work()
    assert partner.calls == 1 and states(flow, first) != ["pending"]

    second = flow.request(1)                      # queued...
    assert flow.ask(second).status_code in (200, 202)
    flow.pump()
    assert states(flow, second) == ["pending"]
    assert step(world, "suspend", "noor", note="failed a security retest").status_code == 200
    flow.work()                                   # ...and the partner is suspended before it goes
    flow.work(minutes=30)
    assert partner.calls == 1                     # nothing more reached the partner
    assert states(flow, second) == ["dead"]       # not lost: the clinic's to handle (DEV-602)
    assert [o["last_code"] for o in flow.operations(second)] == ["connector_suspended"]
