"""GHE-08 AT34 (DEV-608): suspending something also stops what was already queued: a booking
question not yet sent when the country pack is suspended, a suspended customer's webhooks, and a
patient's agreement on an order that is on hold or whose market is off. (A suspended connector is
covered by test_connector_suspension.py.)"""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.connector.adapters import Outcome, PartnerResult
from modules.connector.models import ExternalOperation
from modules.exchange.models import ExchangeRequest
from modules.integration import api as integration
from modules.integration import services as integration_services
from modules.jurisdiction import api as jurisdiction
from modules.trust import api as trust
from modules.trust.models import Tenant
from tests.test_bookingflow import Flow
from tests.test_emergency_number import set_country
from tests.test_exchange import agree, give_profile, made
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture
from tests.test_packs import signed, step
from tests.test_partner_pack_gate import (  # noqa: F401 - fixtures
    RealPartner,
    certify_live,
    choose,
    partners,
    with_partner_booking,
    world,
)
from tests.test_webhooks import Receiver, active, happen

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def test_a_queued_booking_question_is_not_sent_once_the_pack_is_suspended(
        world, monkeypatch):  # noqa: F811
    asked = []

    def submit(self, operation):
        asked.append(operation)
        return PartnerResult(Outcome.ACCEPTED)

    monkeypatch.setattr(RealPartner, "submit", submit)
    flow = Flow(system="")
    set_country(world, flow.web, "GB")
    pack = signed(world, manifest=with_partner_booking())
    certify_live(world)
    assert choose(flow, "acme-booking").status_code == 200
    booking = flow.request(0)
    assert flow.ask(booking).status_code == 200          # queued; the worker has not run yet
    assert step(world, pack, "suspend", "iyer", note="contract under review").status_code == 200
    flow.work()
    assert asked == []
    with tenant_transaction(flow.web.clinic.ctx):
        op = ExternalOperation.objects.get()
        assert (op.state, op.last_code) == ("dead", "market_off")
    again = flow.web.post(f"staff/connector/{op.public_id}/redrive", subject="boss")
    assert again.status_code == 403, again.content       # not while the market is still closed
    assert flow.confirm_by_hand(booking).status_code == 200


def test_a_suspended_customers_webhooks_wait_until_it_is_reinstated(monkeypatch):
    from tests.test_clinician import Practice

    received = Receiver()
    monkeypatch.setattr(integration_services, "http_post", received)
    integration_services.register_subscribers()
    p = Practice()
    p.login("boss", trust.ActorType.FACILITY_USER, "R13")
    active(p)
    happen(p)
    sent = len(received.calls)
    Tenant.objects.filter(public_id=p.clinic.tenant_public_id).update(status="suspended")
    integration.deliver_all_tenants(transport=received)
    assert len(received.calls) == sent          # held, not dropped
    Tenant.objects.filter(public_id=p.clinic.tenant_public_id).update(status="active")
    integration.deliver_all_tenants(transport=received)
    assert len(received.calls) == sent + 1


def test_nothing_is_shared_on_an_order_that_is_on_hold(exchange_world):  # noqa: F811
    platform, clinic, lab = exchange_world
    give_profile(clinic)
    request_id = made(clinic, lab, consent=False)
    where = trust.context_for(platform.tenant_public_id)       # where orders live
    with tenant_transaction(where):
        ExchangeRequest.objects.filter(public_id=request_id).update(on_hold_at="2026-12-01T00:00Z")
    assert agree(clinic, request_id).status_code == 409
    with tenant_transaction(where):
        ExchangeRequest.objects.filter(public_id=request_id).update(on_hold_at=None)
    assert agree(clinic, request_id).status_code == 200


def test_nothing_is_shared_once_the_market_is_switched_off(
        exchange_world, monkeypatch, settings):  # noqa: F811
    _, clinic, lab = exchange_world
    give_profile(clinic)
    request_id = made(clinic, lab, consent=False)
    settings.ZOIKO_PACK_GATING = "enforce"
    monkeypatch.setattr(jurisdiction, "customer_capabilities", lambda *a, **k: frozenset())
    r = agree(clinic, request_id)
    assert r.status_code == 403 and json.loads(r.content)["code"] == "JURISDICTION_INACTIVE"
