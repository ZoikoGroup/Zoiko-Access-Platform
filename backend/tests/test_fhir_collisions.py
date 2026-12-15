# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""Identifier collisions cannot cross-link two patients (GHE-13 T-27, DEV-604).

A result is filed only by the order reference Zoiko issued, never by a source's own report id or
patient number, so two sources (or one source) reusing the same ids file each result on its own
order. A sender tied to one partner organisation cannot file a result on an order that went to
another: the colliding or mistaken reference is held for a person."""
import json

import pytest

from foundation import fhir
from foundation.models import QueuedEmail
from tests.partner_support import issue
from tests.test_exchange import (
    Partner,
    _fhir_partner,
    _report,
    accepted,
    body,
    result,
    world,  # noqa: F401 - a fixture
)
from tests.test_fhir_api import quarantined, send_fhir

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def sender_for(world, speaks_for):
    _fhir_partner(world)                       # the Zoiko staff who record the checks
    _, clinic, _ = world
    r = clinic.post("staff/integrations/partners",
                    {"label": "Lab system", "allowed_types": ["partner.lab."],
                     "speaks_for": speaks_for}, subject="boss")
    assert r.status_code == 201, r.content
    assert body(r)["client"]["speaks_for"] == speaks_for
    return issue(clinic, body(r)["client"])


def lab_patient(raw, ref="Patient/LAB-000123", rid="RES-0042"):
    """The same report id and the lab's own patient number, as two sources might both use."""
    data = json.loads(raw)
    data["subject"], data["id"] = {"reference": ref}, rid
    return json.dumps(data).encode()


def summary(clinic, order):
    got = body(result(clinic, order)).get("result") or {}
    return got.get("summary"), got.get("version")


def test_the_same_report_id_and_lab_patient_number_on_two_orders_never_cross(world):
    _, clinic, lab = world
    sender = _fhir_partner(world)
    first = accepted(clinic, lab)
    second = accepted(clinic, lab, token="ORD-0002", label="Kidney function")
    a = send_fhir(sender, lab_patient(_report(first, text="First order's result.")), "col-0001")
    b = send_fhir(sender, lab_patient(_report(second, text="Second order's result.")), "col-0002")
    assert a.json()["quarantined"] is False and b.json()["quarantined"] is False
    assert summary(clinic, first) == ("First order's result.", 1)
    assert summary(clinic, second) == ("Second order's result.", 1)

    # A correction with the colliding id, for the second order, touches only the second order.
    fix = lab_patient(_report(second, status="corrected", text="Second, corrected."))
    assert send_fhir(sender, fix, "col-0003").json()["quarantined"] is False
    assert summary(clinic, first) == ("First order's result.", 1)
    assert summary(clinic, second) == ("Second, corrected.", 2)


def test_a_sender_tied_to_one_lab_cannot_file_on_an_order_sent_to_another(world):
    _, clinic, lab = world
    other = Partner("R05", "lab2")
    to_other = accepted(clinic, other, token="ORD-0003", label="Chest X-ray")
    to_lab = accepted(clinic, lab)
    sender = sender_for(world, lab.tenant_public_id)

    r = send_fhir(sender, _report(to_other, flag="AA", text="Not ours."), "src-0001")
    assert r.status_code == 202 and r.json()["quarantined"] is True, r.content
    assert r.json()["error"] == "wrong_source"
    assert summary(clinic, to_other) == (None, None)                     # nothing filed
    assert not QueuedEmail.objects.filter(kind="critical_result").exists()  # nobody alerted
    held = [h for h in quarantined(clinic) if h["public_id"] == r.json()["id"]]
    assert held[0]["issues"][0]["path"] == "basedOn[0]"

    ok = send_fhir(sender, _report(to_lab, text="Ours."), "src-0002")
    assert ok.json()["quarantined"] is False and summary(clinic, to_lab) == ("Ours.", 1)


def test_a_sender_tied_to_a_lab_is_still_held_on_retry(world):
    _, clinic, lab = world
    other = Partner("R05", "lab3")
    to_other = accepted(clinic, other, token="ORD-0004")
    sender = sender_for(world, lab.tenant_public_id)
    held = send_fhir(sender, _report(to_other), "src-0003").json()["id"]
    r = clinic.post(f"staff/fhir/quarantine/{held}/retry", {}, subject="boss")
    assert r.status_code == 200, r.content
    assert summary(clinic, to_other) == (None, None)


def test_speaks_for_must_be_an_organisation_reference(world):
    _, clinic, _ = world
    _fhir_partner(world)                                   # signs the administrator in
    r = clinic.post("staff/integrations/partners",
                    {"label": "Lab system", "allowed_types": ["partner.lab."],
                     "speaks_for": "not a reference"}, subject="boss")
    assert r.status_code == 422 and "speaks_for" in body(r)["fields"]


def test_a_lab_patient_number_is_never_how_a_patient_is_found():
    report = json.loads(lab_patient(_report("x" * 22)))
    report["subject"] = {"identifier": {"system": "urn:lab:mrn", "value": "000123"}}
    issues = fhir.validate(report, profile=fhir.UK_CORE)
    assert any(i.path == "subject.identifier" for i in issues)
