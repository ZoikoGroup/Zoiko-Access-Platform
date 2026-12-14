"""Ending every outside connection in one step (API trace T-56; DEV-594): every partner key and
webhook address is revoked and its secret destroyed, waiting deliveries are closed, and everything
received and sent is kept as evidence."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.integration import services
from modules.integration.models import InboundEvent, PartnerClient, WebhookDelivery, WebhookEndpoint
from modules.trust import api as trust
from tests.test_clinician import Practice
from tests.test_partner_events import add as add_partner
from tests.test_partner_events import partner, send
from tests.test_webhooks import Receiver, active, happen

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
CONFIRM = "END ALL CONNECTIONS"


@pytest.fixture(autouse=True)
def dev_login(settings, monkeypatch):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    services.register_subscribers()
    monkeypatch.setattr(services, "http_post", Receiver())        # answers the address check


@pytest.fixture
def clinic():
    practice = Practice()
    practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return practice


def offboard(p, reason="contract_ended", confirm=CONFIRM, subject="boss"):
    return p.post("staff/integrations/offboard", {"reason": reason, "confirm": confirm},
                  subject=subject)


def connected(p):
    """A live partner that has sent one message, a pending one, and a webhook with a delivery
    waiting."""
    live = partner(p)
    assert send(live).status_code in (200, 202)
    assert add_partner(p, label="Not yet issued").status_code == 201
    active(p)
    happen(p)
    with tenant_transaction(p.clinic.ctx):
        WebhookDelivery.objects.update(state="retrying")
    return live


def test_offboarding_revokes_every_credential_and_destroys_the_secrets(clinic):
    live = connected(clinic)
    r = offboard(clinic)
    assert r.status_code == 200, r.content
    done = json.loads(r.content)["offboarding"]
    assert done["revoked"] == {"partner_keys": 2, "webhook_addresses": 1, "deliveries_closed": 1}
    with tenant_transaction(clinic.clinic.ctx):
        assert set(PartnerClient.objects.values_list("state", flat=True)) == {"revoked"}
        assert set(WebhookEndpoint.objects.values_list("state", flat=True)) == {"revoked"}
        assert not PartnerClient.objects.exclude(secret_enc="").exists()
        assert not WebhookEndpoint.objects.exclude(secret_enc="").exists()
        assert set(WebhookDelivery.objects.values_list("state", flat=True)) == {"dead_letter"}
    assert send(live, delivery="delivery-0002").status_code == 401    # the old key is dead


def test_the_evidence_is_kept_and_counted(clinic):
    connected(clinic)
    done = json.loads(offboard(clinic).content)["offboarding"]
    assert done["kept"] == {"partner_keys": 2, "webhook_addresses": 1, "deliveries": 1,
                            "messages_received": 1}
    with tenant_transaction(clinic.clinic.ctx):
        assert InboundEvent.objects.count() == 1
        event = AuditEvent.objects.get(action="integration.offboarded")
        revokes = AuditEvent.objects.filter(reason_code="offboarded").count()
    assert event.reason_code == "contract_ended"
    assert event.details["revoked_partner_keys"] == 2 and event.details["kept_deliveries"] == 1
    assert revokes == 3                              # one row per key and address revoked


def test_a_second_run_finds_nothing_more(clinic):
    connected(clinic)
    offboard(clinic)
    done = json.loads(offboard(clinic).content)["offboarding"]
    assert done["revoked"] == {"partner_keys": 0, "webhook_addresses": 0, "deliveries_closed": 0}


@pytest.mark.parametrize("reason,confirm,field", [
    ("bored", CONFIRM, "reason"), (None, CONFIRM, "reason"),
    ("other", "end all connections", "confirm"), ("other", True, "confirm"),
])
def test_a_reason_and_the_exact_confirmation_are_needed(clinic, reason, confirm, field):
    connected(clinic)
    r = offboard(clinic, reason=reason, confirm=confirm)
    assert r.status_code == 422 and field in r.content.decode()
    with tenant_transaction(clinic.clinic.ctx):
        assert PartnerClient.objects.filter(state="active").exists()


def test_only_a_customer_administrator_can_offboard(clinic):
    connected(clinic)
    assert offboard(clinic, subject="ops").status_code == 403
    with tenant_transaction(clinic.clinic.ctx):
        assert PartnerClient.objects.filter(state="active").exists()
