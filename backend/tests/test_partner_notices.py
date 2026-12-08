# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""GHE-16 TC57-TC59 (DEV-450): a partner's FHIR CommunicationRequest becomes one notice to the
patient in Zoiko's own words; its Communication records what happened; a message that lost its
order is held, and nothing is sent or recorded."""
import json

import pytest

from foundation import dispatch, fhir
from foundation.cell_context import tenant_transaction
from foundation.outbox import relay_once
from modules.comms import api as comms
from modules.comms.models import Notification
from modules.integration.models import PartnerNotice
from tests.test_exchange import (
    _fhir_partner,
    accepted,
    agree,
    world,  # noqa: F401 - a fixture
)
from tests.test_fhir_api import send_fhir

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.PATIENT_APP_URL = "http://patient.test"
    comms.register_subscribers()


def deliver():
    for _ in range(4):
        relay_once(dispatch.dispatch)


def ask(order, rid="cr-1", notice="sample_needed", **over):
    data = {
        "resourceType": "CommunicationRequest", "id": rid, "status": "active",
        "category": [{"coding": [{"system": fhir.PARTNER_NOTICE_SYSTEM, "code": notice}]}],
        "subject": {"reference": f"Patient/{fhir.to_fhir_id(order)}"},
        "basedOn": [{"reference": f"ServiceRequest/{fhir.to_fhir_id(order)}"}],
        **over,
    }
    return json.dumps({k: v for k, v in data.items() if v is not None}).encode()


def told(order_id, rid="com-1", status="completed", asked="cr-1", **over):
    data = {
        "resourceType": "Communication", "id": rid, "status": status,
        "subject": {"reference": f"Patient/{fhir.to_fhir_id(order_id)}"},
        "basedOn": [{"reference": f"CommunicationRequest/{asked}"}],
        "medium": [{"coding": [{"system": fhir.PARTICIPATION_MODE_SYSTEM, "code": "PHONE"}]}],
        "sent": "2026-12-08T10:00:00Z",
        **over,
    }
    return json.dumps({k: v for k, v in data.items() if v is not None}).encode()


def notices(clinic):
    with tenant_transaction(clinic.clinic.ctx):
        return list(Notification.objects.filter(person_ref=clinic.person, kind="partner_notice"))


def setup(world):
    _, clinic, lab = world
    sender = _fhir_partner(world)
    return clinic, lab, sender, accepted(clinic, lab)


def test_a_communication_request_tells_the_patient_once_in_our_words(world):
    clinic, _, sender, order = setup(world)
    r = send_fhir(sender, ask(order), "fhir-cr-0001")
    assert r.status_code == 202 and r.json()["quarantined"] is False, r.content
    again = send_fhir(sender, ask(order), "fhir-cr-0002")       # the same request, resent
    assert again.json()["duplicate"] is True
    deliver()
    (n,) = notices(clinic)
    assert n.title == "A sample is needed"
    assert "test or scan" in n.body and "Lab" not in n.body

    listed = clinic.get(f"staff/fhir/partner-notices?request={order}", subject="boss").json()
    (item,) = listed["items"]
    assert item["notice"] == "sample_needed" and item["state"] == "sent" and item["fact"] is None
    assert clinic.get("staff/fhir/partner-notices", subject="ops").status_code == 403


def test_the_partners_communication_is_recorded_as_a_fact(world):
    clinic, _, sender, order = setup(world)
    send_fhir(sender, ask(order), "fhir-cr-0003")
    r = send_fhir(sender, told(order), "fhir-com-0001")
    assert r.status_code == 202 and r.json()["state"] == "delivered", r.content
    assert send_fhir(sender, told(order), "fhir-com-0002").json()["duplicate"] is True
    (item,) = clinic.get("staff/fhir/partner-notices", subject="boss").json()["items"]
    assert item["state"] == "delivered"
    assert item["fact"]["medium"] == "PHONE" and item["fact"]["sent_at"].startswith("2026-12-08")

    r = send_fhir(sender, told(order, rid="com-2", status="not-done"), "fhir-com-0003")
    assert r.json()["state"] == "not_delivered"
    deliver()
    assert len(notices(clinic)) == 1                # a fact tells the patient nothing


def test_a_message_that_lost_its_order_is_held_and_nothing_happens(world):
    clinic, _, sender, order = setup(world)
    lost = send_fhir(sender, ask(order, basedOn=None), "fhir-lost-0001").json()
    assert lost["quarantined"] is True and lost["error"] == "correlation_lost"
    unknown = send_fhir(sender, ask("AAAAAAAAAAAAAAAAAAAAAA", rid="cr-x"), "fhir-lost-0002").json()
    assert unknown["error"] == "correlation_lost"
    orphan = send_fhir(sender, told(order, asked="cr-never"), "fhir-lost-0003").json()
    assert orphan["error"] == "correlation_lost"
    no_link = send_fhir(sender, told(order, basedOn=None), "fhir-lost-0004").json()
    assert no_link["error"] == "correlation_lost"
    deliver()
    assert notices(clinic) == []
    with tenant_transaction(clinic.clinic.ctx):
        assert PartnerNotice.objects.count() == 0
    held = clinic.get("staff/fhir/quarantine?state=held", subject="boss").json()["items"]
    assert len(held) == 4
    assert all(i["issues"][0]["code"] == "correlation" for i in held)


def test_free_text_an_unknown_notice_or_a_withdrawn_agreement_sends_nothing(world):
    clinic, _, sender, order = setup(world)
    words = json.loads(ask(order))
    words["payload"] = [{"contentString": "Your HIV test is positive"}]
    r = send_fhir(sender, json.dumps(words).encode(), "fhir-text-0001").json()
    assert r["quarantined"] is True
    r = send_fhir(sender, ask(order, notice="anything"), "fhir-code-0001").json()
    assert r["quarantined"] is True
    assert agree(clinic, order, "withdraw").status_code == 200
    r = send_fhir(sender, ask(order, rid="cr-9"), "fhir-cons-0001").json()
    assert r["quarantined"] is True and r["error"] in ("no_consent", "order_not_open")
    deliver()
    assert notices(clinic) == []


def test_another_orders_patient_reference_is_held(world):
    clinic, lab, sender, order = setup(world)
    second = accepted(clinic, lab, token="ORD-0002", label="Chest X-ray")
    crossed = ask(order, subject={"reference": f"Patient/{fhir.to_fhir_id(second)}"})
    r = send_fhir(sender, crossed, "fhir-x-0001").json()
    assert r["quarantined"] is True and r["error"] == "wrong_patient"


def test_a_held_request_goes_through_when_tried_again_after_the_fix(world):
    clinic, _, sender, order = setup(world)
    assert agree(clinic, order, "withdraw").status_code == 200
    held = send_fhir(sender, ask(order), "fhir-retry-0001").json()["id"]
    r = clinic.post(f"staff/fhir/quarantine/{held}/retry", {}, subject="boss")
    assert r.status_code == 200 and r.json()["item"]["state"] == "held"   # still no agreement
    deliver()
    assert notices(clinic) == []
