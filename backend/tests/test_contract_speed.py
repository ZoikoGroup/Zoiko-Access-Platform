# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""GHE-18 C-08 (DEV-887): partner latency beyond the contract opens the circuit.

The certification's scope may carry the contract's speed terms: how fast the partner must answer,
and how many bad calls in a row open the circuit. An answer slower than agreed is still used (the
work is done), but counts against the circuit like a failed call; enough of them in a row pause
the partner, and its work waits in its own local state as before. Without terms nothing changes.
"""
import datetime as dt
import json
import time

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock
from modules.connector import adapters, circuit
from modules.connector import api as connector
from modules.connector.adapters import AdapterUnavailable, Outcome, PartnerResult
from modules.connector.models import CertStage, ConnectorCertification
from tests.test_certification_scope import _fields
from tests.test_connector_certification import (
    SCOPE,
    dev_login,  # noqa: F401 - a fixture
    partner,  # noqa: F401 - a fixture
    step,
)
from tests.test_connector_circuit import T0, ask, market_open, state_of, tick  # noqa: F401
from tests.test_platform import Platform
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.usefixtures("rls_probe", "market_open")]   # the market allows bookings

KEY = "slowlab"


class Slow:
    """A partner that answers, after `delay` seconds, or is down."""

    key = KEY
    idempotent = True
    simulated = False

    def __init__(self):
        self.delay, self.down, self.calls = 0.0, False, 0

    def _answer(self):
        self.calls += 1
        if self.down:
            raise AdapterUnavailable("down")
        time.sleep(self.delay)
        return PartnerResult(Outcome.CONFIRMED, partner_ref=f"P{self.calls}")

    def submit(self, operation):
        return self._answer()

    def query(self, operation):
        return self._answer()


@pytest.fixture
def slow():
    adapters.clear()
    fake = Slow()
    adapters.register(fake)
    yield fake
    adapters.clear()


@pytest.fixture
def zoiko():
    w = Platform()
    for subject, role in (("sam", "R11"), ("iyer", "R12")):
        w.staff(subject, role)
    return w


def contract(zoiko, max_response_ms=None, failures_to_open=None):
    with tenant_transaction(zoiko.ctx):
        ConnectorCertification.objects.create(
            connector_key=KEY, profile_version="1", stage=CertStage.LIVE, enrolled_by_ref="x",
            regions=["GB"], use_cases=["lab_order"], contract_ref="MSA-2026-009",
            max_response_ms=max_response_ms, failures_to_open=failures_to_open,
            cell_id=zoiko.ctx.cell_id, tenant_id=zoiko.ctx.tenant_id)


def confirmed(world, ops):
    with tenant_transaction(world.ctx):
        return [connector.get_operation(o["public_id"])["state"] for o in ops]


def test_answers_slower_than_the_contract_open_the_circuit_but_are_kept(zoiko, slow):
    contract(zoiko, max_response_ms=100, failures_to_open=2)
    world, clock = World(), FixedClock(T0)
    slow.delay = 0.25                                       # 250 ms against 100 agreed
    ops = [ask(world, KEY, clock) for _ in range(2)]
    tick(world, clock)
    assert confirmed(world, ops) == ["confirmed"] * 2         # the work was done all the same
    got = state_of(world, KEY, clock)
    assert got["state"] == "open" and got["last_code"] == "slow_response"
    waiting = ask(world, KEY, clock)
    calls = slow.calls
    clock.advance(dt.timedelta(minutes=2))
    tick(world, clock)
    assert slow.calls == calls and confirmed(world, [waiting]) == ["pending"]   # waits locally


def test_answers_within_the_contract_keep_it_closed(zoiko, slow):
    contract(zoiko, max_response_ms=2000, failures_to_open=2)
    world, clock = World(), FixedClock(T0)
    slow.delay = 0.01
    ops = [ask(world, KEY, clock) for _ in range(3)]
    tick(world, clock)
    assert confirmed(world, ops) == ["confirmed"] * 3
    assert state_of(world, KEY, clock)["state"] == "closed"


def test_the_contract_sets_how_many_failures_open_it(zoiko, slow):
    contract(zoiko, failures_to_open=2)
    world, clock = World(), FixedClock(T0)
    slow.down = True
    for _ in range(2):
        ask(world, KEY, clock)
    tick(world, clock)
    assert state_of(world, KEY, clock)["state"] == "open"


def test_without_contract_terms_the_developers_numbers_stay(slow):
    world, clock = World(), FixedClock(T0)                   # no platform, no certification
    slow.delay, slow.down = 0.0, True
    for _ in range(circuit.THRESHOLD - 1):
        ask(world, KEY, clock)
    tick(world, clock)
    assert state_of(world, KEY, clock)["state"] == "closed"  # 4 of 5: not yet


def test_a_suspended_versions_terms_do_not_count(zoiko, slow):
    contract(zoiko, max_response_ms=100, failures_to_open=1)
    with tenant_transaction(zoiko.ctx):
        ConnectorCertification.objects.filter(connector_key=KEY).update(
            stage=CertStage.SUSPENDED)
        assert connector.certification.contract_terms(KEY) == {
            "max_response_ms": None, "failures_to_open": None}


def test_support_sets_the_terms_with_the_scope_and_they_are_checked(zoiko, partner):
    assert step(zoiko, "enrol", "sam").status_code == 201
    for bad, field in (({"max_response_ms": 50}, "max_response_ms"),
                       ({"max_response_ms": "2000"}, "max_response_ms"),
                       ({"failures_to_open": 0}, "failures_to_open"),
                       ({"failures_to_open": 21}, "failures_to_open")):
        r = step(zoiko, "scope", "sam", **SCOPE, **bad)
        assert r.status_code == 422 and _fields(r) == [field], bad
    r = step(zoiko, "scope", "sam", **SCOPE, max_response_ms=1500, failures_to_open=3)
    assert r.status_code == 200
    got = json.loads(r.content)["certification"]
    assert got["max_response_ms"] == 1500 and got["failures_to_open"] == 3
    assert step(zoiko, "certify", "iyer").status_code == 200
    assert step(zoiko, "scope", "sam", **SCOPE, max_response_ms=9000).status_code == 409
