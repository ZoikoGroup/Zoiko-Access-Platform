# ruff: noqa: F811 (pytest fixtures imported from test_webhooks are named as arguments)
"""A partner that misses its delivery target gets its own incident (GHE-20 G-09, DEV-463)."""
import uuid

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import utc_now
from modules.integration import partner_slo
from modules.integration.models import DeliveryState, WebhookDelivery, WebhookEndpoint
from modules.trust import api as trust
from tests.test_webhooks import active, dev_login, p, receiver  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def deliveries(p, endpoint_ref, delivered, failed):
    with tenant_transaction(p.clinic.ctx):
        endpoint = WebhookEndpoint.objects.get(public_id=endpoint_ref)
        for n in range(delivered + failed):
            ok = n < delivered
            WebhookDelivery.objects.create(
                endpoint=endpoint, event_id=uuid.uuid4(), event_type="booking.test.v1",
                body="{}", next_attempt_at=utc_now(), attempts=1,
                state=DeliveryState.DELIVERED if ok else DeliveryState.DEAD_LETTER)


def partner_incidents(world):
    with tenant_transaction(world.ctx):
        return [i for i in trust.list_incidents() if i["partner_ref"]]


@pytest.fixture
def world():
    from tests.test_platform import Platform
    return Platform()


def test_a_partner_below_target_opens_its_own_incident_once(p, receiver, world):
    ep = active(p, url="https://slow.example.org/hooks", label="Slow partner")
    deliveries(p, ep["public_id"], delivered=18, failed=4)

    assert partner_slo.check_all_tenants() == 1
    assert partner_slo.check_all_tenants() == 0                 # one open incident per address
    [incident] = partner_incidents(world)
    assert incident["partner_ref"] == ep["public_id"]
    assert incident["safety_impact"] is False
    assert "18 of 22" in incident["details"]
    assert "Platform availability budget" in incident["details"]
    assert "slow.example.org" not in incident["details"]          # the address itself stays out


def test_a_partner_on_target_or_with_too_little_traffic_raises_nothing(p, receiver, world):
    good = active(p, url="https://good.example.org/hooks", label="Good partner")
    quiet = active(p, url="https://quiet.example.org/hooks", label="Quiet partner")
    deliveries(p, good["public_id"], delivered=200, failed=1)
    deliveries(p, quiet["public_id"], delivered=2, failed=5)

    assert partner_slo.check_all_tenants() == 0
    assert partner_incidents(world) == []
    with tenant_transaction(p.clinic.ctx):
        figures = {m["endpoint_ref"]: m for m in partner_slo.measure()}
    assert figures[good["public_id"]]["breached"] is False
    assert figures[quiet["public_id"]]["tried"] == 7 and not figures[quiet["public_id"]]["breached"]


def test_the_target_comes_from_settings(p, receiver, world, settings):
    settings.PARTNER_DELIVERY_TARGET = 0.8
    ep = active(p, url="https://ok.example.org/hooks", label="Fair partner")
    deliveries(p, ep["public_id"], delivered=18, failed=4)            # 81.8%
    assert partner_slo.check_all_tenants() == 0
