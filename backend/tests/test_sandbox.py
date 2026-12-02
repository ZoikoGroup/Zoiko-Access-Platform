"""A partner developer's sandbox: synthetic patients and a message checker (DEV-329)."""

import json

import pytest

from foundation import fhir, synthetic
from tests.test_exchange import Partner, body
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def zoiko_platform():
    """Sandbox orders live in Zoiko's own platform space, as every exchange order does."""
    return Platform()


def _lab_login(partner, subject="tech"):
    """A second login at the same partner, for the lab work itself: a developer (R10) builds and
    tests the connection, a lab technician (R05) accepts and delivers orders."""
    from foundation.cell_context import tenant_transaction
    from modules.trust import api as trust

    with tenant_transaction(partner.ctx):
        actor = trust.register_actor(
            actor_type=trust.ActorType.FACILITY_USER, issuer="idp", subject=subject)
        trust.assign_role(actor_public_id=actor.public_id, organization_public_id=partner.org,
                          role_code="R05", by="system")
    return subject


def test_every_synthetic_patient_is_plainly_synthetic_and_its_messages_behave_as_promised():
    rows = synthetic.sandbox()
    assert len(rows) == 5
    for r in rows:
        assert r["id"].startswith("synthetic-") and r["name"].startswith("Synthetic ")
        assert r["birth_date"][:4] in ("1900", "2099")
        assert fhir.validate(r["order"], profile=fhir.UK_CORE) == []
        assert r["name"] not in json.dumps(r["order"]) + json.dumps(r["report"])  # names nobody
        assert r["expect"] == ("held" if r["scenario"] == "held" else "accepted")
    assert {r["scenario"] for r in rows} == {"normal", "abnormal", "critical", "corrected", "held"}


def test_a_partner_developer_gets_the_sandbox_and_nobody_else_does():
    dev = Partner("R10", "dev1")
    r = dev.call("get", "portal/sandbox")
    assert r.status_code == 200 and len(body(r)["patients"]) == 5
    lab = Partner("R05", "lab9")
    assert lab.call("get", "portal/sandbox").status_code == 403


def test_the_checker_says_accepted_or_held_and_why():
    dev = Partner("R10", "dev2")
    good = synthetic.example_report(synthetic.PATIENTS[0])
    assert body(dev.call("post", "portal/sandbox/check", good)) == {"result": "accepted",
                                                                     "issues": []}
    bad = {**good, "code": {"coding": [{"system": "http://loinc.org", "code": "57021-8"}]}}
    got = body(dev.call("post", "portal/sandbox/check", bad))
    assert got["result"] == "held" and got["issues"]
    huge = {**good, "conclusion": "x" * 70_000}
    assert dev.call("post", "portal/sandbox/check", huge).status_code == 422


def test_the_checker_reads_an_hl7_v2_result_too():
    from tests.test_hl7 import oru

    dev = Partner("R10", "dev3")
    raw = oru(placer="synthetic-001-order")
    r = dev.client.post("/api/v1/portal/sandbox/check", raw, content_type="text/plain",
                        HTTP_AUTHORIZATION=f"Bearer dev:{dev.tenant_public_id}:idp:dev3")
    assert r.status_code == 200 and body(r)["result"] == "accepted", r.content
    bad = dev.client.post("/api/v1/portal/sandbox/check", r"MSH|^~\&|A|B|C|D|1||ADT^A01|1|P|2.5",
                          content_type="text/plain",
                          HTTP_AUTHORIZATION=f"Bearer dev:{dev.tenant_public_id}:idp:dev3")
    assert body(bad)["result"] == "held" and "ORU" in body(bad)["issues"][0]["text"]


# ------------------------------------ pretend clinic for end-to-end sandbox orders (DEV-404)
@pytest.mark.usefixtures("zoiko_platform")
def test_pretend_clinic_creates_sandbox_order_with_synthetic_patient_and_fhir_order():
    dev = Partner("R10", "dev4")
    res = dev.call(
        "post",
        "portal/sandbox/orders",
        {"patient": "synthetic-001", "kind": "lab_order", "test_code": "26604007",
         "urgency": "routine"},
    )
    assert res.status_code == 201, res.content
    data = body(res)
    order = data["order"]
    assert order["from"] == "Pretend Clinic UK"
    assert order["ref_no"].startswith("XCH-")
    assert order["token"].startswith("SYN-001-")
    assert order["consent"] == "granted"
    assert order["identity"] == {"name": "Synthetic Testpatient Alpha", "birth_date": "1900-01-01"}
    assert order["state"] == "requested"

    fhir_order = data["fhir_order"]
    assert fhir_order["resourceType"] == "ServiceRequest"
    assert fhir_order["status"] == "active"
    assert fhir_order["intent"] == "order"
    assert fhir_order["code"]["coding"][0]["code"] == "26604007"

    # Listed in portal/sandbox/orders
    listed = body(dev.call("get", "portal/sandbox/orders"))["orders"]
    assert len(listed) == 1
    assert listed[0]["id"] == order["id"]
    assert listed[0]["from"] == "Pretend Clinic UK"

    # Also appears in the partner's own incoming list, for its lab login
    tech = _lab_login(dev)
    incoming = body(dev.call("get", "exchange/incoming", subject=tech))["requests"]
    assert any(r["id"] == order["id"] for r in incoming)


@pytest.mark.usefixtures("zoiko_platform")
def test_sandbox_order_validation_and_unauthorized_refusal():
    dev = Partner("R10", "dev5")
    # Non-synthetic patient rejected
    orders = "portal/sandbox/orders"
    assert dev.call("post", orders, {"patient": "real-patient-999"}).status_code == 422
    # Invalid order kind rejected
    assert dev.call("post", orders, {"kind": "unsupported_kind"}).status_code == 422
    # Invalid urgency rejected
    assert dev.call("post", orders, {"urgency": "immediate"}).status_code == 422

    # Non-developer role refused
    lab = Partner("R05", "tech1")
    assert lab.call("post", orders, {"patient": "synthetic-001"}).status_code == 403
    assert lab.call("get", orders).status_code == 403


@pytest.mark.usefixtures("zoiko_platform")
def test_end_to_end_sandbox_order_lifecycle_with_doctor_review():
    partner = Partner("R10", "dev7")
    tech = _lab_login(partner)

    # 1. Create sandbox order from Pretend Clinic
    created = body(
        partner.call(
            "post",
            "portal/sandbox/orders",
            {"patient": "synthetic-002", "kind": "lab_order", "test_code": "26604007"},
        )
    )["order"]
    order_id = created["id"]
    assert created["state"] == "requested"

    # 2. Partner accepts the order
    accepted = partner.call("post", f"exchange/incoming/{order_id}/accept", subject=tech)
    assert accepted.status_code == 200, accepted.content
    assert body(accepted)["request"]["state"] == "accepted"

    # 3. Partner starts processing the order
    started = partner.call("post", f"exchange/incoming/{order_id}/start", subject=tech)
    assert started.status_code == 200, started.content
    assert body(started)["request"]["state"] == "in_progress"

    # 4. Review is refused before result is delivered
    assert partner.call("post", f"portal/sandbox/orders/{order_id}/review").status_code == 409

    # 5. Partner delivers the result
    delivered = partner.call(
        "post",
        f"exchange/incoming/{order_id}/deliver",
        {
            "result_ref": "LAB-SYN-002",
            "summary": "Haemoglobin 115 g/L (slightly low)",
            "flag": "abnormal",
            "values": [
                {
                    "name": "Haemoglobin",
                    "code": "271026005",
                    "value": 115,
                    "unit": "g/L",
                    "low": 130,
                    "high": 170,
                    "flag": "low",
                }
            ],
        },
        subject=tech,
    )
    assert delivered.status_code == 200, delivered.content
    assert body(delivered)["request"]["state"] == "result_available"

    # 6. Simulate Pretend Clinic doctor reviewing the result
    reviewed = partner.call("post", f"portal/sandbox/orders/{order_id}/review")
    assert reviewed.status_code == 200, reviewed.content
    order_rev = body(reviewed)["order"]
    assert order_rev["state"] == "reviewed"
    assert order_rev["result_flag"] == "abnormal"


@pytest.mark.usefixtures("zoiko_platform")
def test_end_to_end_sandbox_order_cancellation():
    dev = Partner("R10", "dev6")
    created = body(
        dev.call(
            "post",
            "portal/sandbox/orders",
            {"patient": "synthetic-003", "kind": "lab_order", "urgency": "urgent"},
        )
    )["order"]
    order_id = created["id"]
    assert created["state"] == "requested"

    # Simulate Pretend Clinic cancellation
    cancelled = dev.call("post", f"portal/sandbox/orders/{order_id}/cancel")
    assert cancelled.status_code == 200, cancelled.content
    assert body(cancelled)["order"]["state"] == "cancelled"

    # A cancelled order cannot be accepted
    tech = _lab_login(dev)
    assert dev.call("post", f"exchange/incoming/{order_id}/accept", subject=tech).status_code == 409


@pytest.mark.usefixtures("zoiko_platform")
def test_sandbox_orders_are_tenant_isolated():
    p1 = Partner("R10", "tenant_a")
    p2 = Partner("R10", "tenant_b")

    # Order created for p1
    o1 = body(p1.call("post", "portal/sandbox/orders", {"patient": "synthetic-001"}))["order"]

    # p1 sees it
    assert any(o["id"] == o1["id"] for o in body(p1.call("get", "portal/sandbox/orders"))["orders"])

    # p2 does not see it
    theirs = body(p2.call("get", "portal/sandbox/orders"))["orders"]
    assert not any(o["id"] == o1["id"] for o in theirs)
    tech2 = _lab_login(p2)
    incoming2 = body(p2.call("get", "exchange/incoming", subject=tech2))["requests"]
    assert not any(r["id"] == o1["id"] for r in incoming2)

    # p2 cannot review or cancel p1's order
    assert p2.call("post", f"portal/sandbox/orders/{o1['id']}/review").status_code == 404
    assert p2.call("post", f"portal/sandbox/orders/{o1['id']}/cancel").status_code == 404

