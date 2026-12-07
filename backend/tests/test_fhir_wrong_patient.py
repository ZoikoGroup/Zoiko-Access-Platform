# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""A lab system's report that names another order's patient reference is held for a person
(DEV-582): for a first result and for a correction, and it alerts nobody."""
import json

import pytest

from foundation import fhir
from tests.test_exchange import (
    _fhir_partner,
    _report,
    accepted,
    body,
    give_email,
    mails,
    result,
    world,  # noqa: F401 - a fixture
)
from tests.test_fhir_api import send_fhir

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def about(report: bytes, subject: str) -> bytes:
    data = json.loads(report)
    data["subject"] = {"reference": f"Patient/{fhir.to_fhir_id(subject)}"}
    return json.dumps(data).encode()


def two_orders(world):
    _, clinic, lab = world
    sender = _fhir_partner(world)
    give_email(clinic, clinic.desk, "desk@clinic.test")
    first = accepted(clinic, lab)
    second = accepted(clinic, lab, token="ORD-0002", label="Chest X-ray")
    return clinic, sender, first, second


def test_a_report_about_this_orders_own_patient_reference_is_filed(world):
    clinic, sender, first, _ = two_orders(world)
    r = send_fhir(sender, about(_report(first), first), "fhir-own-0001")
    assert r.status_code == 202 and r.json()["quarantined"] is False, r.content


def test_a_report_about_another_orders_patient_reference_is_held_and_alerts_nobody(world):
    clinic, sender, first, second = two_orders(world)
    crossed = about(_report(first, flag="AA", text="Potassium 6.8 mmol/L."), second)
    r = send_fhir(sender, crossed, "fhir-cross-0001")
    assert r.status_code == 202 and r.json()["quarantined"] is True, r.content
    assert r.json()["error"] == "wrong_patient"
    assert not body(result(clinic, first)).get("result")
    assert mails("critical_result") == []


def test_a_correction_about_another_orders_patient_reference_changes_nothing(world):
    clinic, sender, first, second = two_orders(world)
    send_fhir(sender, about(_report(first, text="Right."), first), "fhir-corr-0001")
    crossed = about(_report(first, "rep-902", "corrected", flag="AA", text="Someone else."), second)
    r = send_fhir(sender, crossed, "fhir-corr-0002")
    assert r.status_code == 202 and r.json()["quarantined"] is True, r.content
    got = body(result(clinic, first))["result"]
    assert got["version"] == 1 and got["summary"] == "Right."
    assert mails("critical_result") == []


def test_trying_a_crossed_report_again_does_not_let_it_in(world):
    clinic, sender, first, second = two_orders(world)
    held = send_fhir(sender, about(_report(first), second), "fhir-again-0001").json()["id"]
    r = clinic.post(f"staff/fhir/quarantine/{held}/retry", {}, subject="boss")
    assert r.status_code == 200, r.content
    assert not body(result(clinic, first)).get("result")
