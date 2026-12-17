# ruff: noqa: F811  (a pytest fixture imported from another test file is named as an argument)
"""GHE-18 C-10 (DEV-643): a service a clinic withdrew for safety cannot be listed again until
Zoiko's clinical safety officer (R12) clears it, saying what they checked. Support (R11) can see the
list but cannot clear; the clinic cannot get round it; and the cleared service is still reviewed and
published again before anyone can book it."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from tests.test_api import API
from tests.test_listing_states import (  # noqa: F401 - p and dev_login are fixtures
    dev_login,
    listing,
    make,
    offered_names,
    p,
    publish_fully,
    state_of,
)
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture
def zoiko():
    plat = Platform()
    plat.staff("vikram", "R11")
    plat.staff("iyer", "R12")
    return plat


def holds(zoiko, who):
    r = zoiko.client.get(API + "platform/safety-holds",
                         **zoiko.header(zoiko.tenant_public_id, who))
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def clear(zoiko, who, customer, service, note="Checked the device recall notice; resolved"):
    return zoiko.client.post(
        API + f"platform/safety-holds/{customer}/{service}/clear",
        json.dumps({"note": note}), content_type="application/json",
        **zoiko.header(zoiko.tenant_public_id, who))


def withdrawn_for_safety(p, name="Dermatology"):
    service = make(p, name=name)
    publish_fully(p, service)
    r = p.post(f"services/{service}/listing",
               {"action": "suspend", "note": "Faulty dermatoscope", "for_safety": True},
               subject="boss")
    assert r.status_code == 200, r.content
    assert json.loads(r.content)["service"]["safety_hold"]["reason"] == "Faulty dermatoscope"
    return service


def test_a_service_withdrawn_for_safety_cannot_start_again_until_the_cso_clears_it(p, zoiko):
    service = withdrawn_for_safety(p)
    assert "Dermatology" not in offered_names(p)
    refused = listing(p, service, "restart", "boss2")
    assert refused.status_code == 403 and json.loads(refused.content)["fields"] == [
        "safety_clearance"]
    assert state_of(p, service) == "suspended"

    seen = holds(zoiko, "iyer")
    assert seen["can_clear"] is True
    [row] = [h for h in seen["holds"] if h["id"] == service]
    assert row["reason"] == "Faulty dermatoscope" and row["customer"]["id"] == (
        p.clinic.tenant_public_id)
    assert clear(zoiko, "iyer", p.clinic.tenant_public_id, service).status_code == 200
    assert not [h for h in holds(zoiko, "iyer")["holds"] if h["id"] == service]

    # Cleared: the clinic starts again, and it goes through review and publishing once more.
    assert listing(p, service, "restart", "boss2").status_code == 200
    assert state_of(p, service) == "draft" and "Dermatology" not in offered_names(p)
    publish_fully(p, service)
    assert "Dermatology" in offered_names(p)


def test_support_sees_the_list_but_only_the_safety_officer_clears(p, zoiko):
    service = withdrawn_for_safety(p)
    seen = holds(zoiko, "vikram")
    assert seen["can_clear"] is False and any(h["id"] == service for h in seen["holds"])
    assert clear(zoiko, "vikram", p.clinic.tenant_public_id, service).status_code == 403
    # Clinic staff cannot reach the platform routes at all.
    r = p.get("platform/safety-holds", subject="boss")
    assert r.status_code == 403
    assert listing(p, service, "restart", "boss").status_code == 403


def test_a_clearance_needs_a_note_and_a_held_service(p, zoiko):
    service = withdrawn_for_safety(p)
    customer = p.clinic.tenant_public_id
    bad = clear(zoiko, "iyer", customer, service, note="ok")
    assert bad.status_code == 422 and json.loads(bad.content)["fields"] == ["note"]
    assert clear(zoiko, "iyer", customer, service).status_code == 200
    assert clear(zoiko, "iyer", customer, service).status_code == 409        # nothing left to clear
    plain = make(p, name="Physiotherapy")
    publish_fully(p, plain)
    assert listing(p, plain, "suspend", "boss", "Room closed").status_code == 200
    assert clear(zoiko, "iyer", customer, plain).status_code == 409          # not a safety hold
    assert listing(p, plain, "restart", "boss").status_code == 200           # ordinary: as before
    assert clear(zoiko, "iyer", zoiko.tenant_public_id, service).status_code == 404


def test_a_new_safety_problem_after_a_clearance_needs_a_new_clearance(p, zoiko):
    service = withdrawn_for_safety(p)
    customer = p.clinic.tenant_public_id
    assert clear(zoiko, "iyer", customer, service).status_code == 200
    again = p.post(f"services/{service}/listing",
                   {"action": "suspend", "note": "Second fault found", "for_safety": True},
                   subject="boss")
    assert again.status_code == 200
    assert listing(p, service, "restart", "boss").status_code == 403
    assert [h["reason"] for h in holds(zoiko, "iyer")["holds"] if h["id"] == service] == [
        "Second fault found"]


def test_for_safety_is_only_for_a_suspension_and_everything_is_audited(p, zoiko):
    draft = make(p, name="Physiotherapy")
    r = p.post(f"services/{draft}/listing",
               {"action": "request", "note": "Registration no. 12345", "for_safety": True},
               subject="ops")
    assert r.status_code == 422 and json.loads(r.content)["fields"] == ["for_safety"]
    service = withdrawn_for_safety(p)
    assert any(h["id"] == service for h in holds(zoiko, "iyer")["holds"])
    assert clear(zoiko, "iyer", p.clinic.tenant_public_id, service).status_code == 200
    with tenant_transaction(p.clinic.ctx):
        actions = set(AuditEvent.objects.filter(object_ref=service).values_list(
            "action", flat=True))
    assert {"service.listing_suspend_for_safety", "service.safety_cleared"} <= actions
    with tenant_transaction(zoiko.ctx):
        mine = set(AuditEvent.objects.values_list("action", flat=True))
    assert {"platform.safety_holds_viewed", "platform.safety_hold_cleared"} <= mine
