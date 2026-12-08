# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""GHE-05 AT-11 (DEV-455): a report naming its patient by an identifier from another assigning
authority is held and never matched to anyone, whatever the value."""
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


def named_by(report: bytes, system: str, value: str) -> bytes:
    data = json.loads(report)
    data["subject"] = {"identifier": {"system": system, "value": value}}
    return json.dumps(data).encode()


@pytest.mark.parametrize("system, value", [
    ("https://fhir.nhs.uk/Id/nhs-number", "9434765919"),
    ("urn:other-lab:mrn", "MRN-55501"),
    ("urn:zoiko:order", "ORD-0001"),             # even our own order number is not a patient id
])
def test_a_patient_named_by_another_authority_is_held_and_nothing_is_filed(world, system, value):
    _, clinic, lab = world
    sender = _fhir_partner(world)
    give_email(clinic, clinic.desk, "desk@clinic.test")
    order = accepted(clinic, lab)
    r = send_fhir(sender, named_by(_report(order, flag="AA", text="Potassium 6.8."), system, value),
                  f"fhir-auth-{abs(hash(system)) % 10000:04d}")
    assert r.status_code == 202 and r.json()["quarantined"] is True, r.content
    codes = [i["code"] for i in r.json()["issues"]]
    assert "assigning_authority" in codes          # (a national number is also "forbidden")
    assert value not in r.content.decode()
    assert not body(result(clinic, order)).get("result")
    assert mails("critical_result") == []


def test_the_validator_names_the_rule_and_a_proper_reference_still_passes():
    bad = {"resourceType": "Observation", "status": "final",
           "code": {"coding": [{"system": fhir.SNOMED, "code": "271649006"}]},
           "subject": {"identifier": {"system": "urn:x", "value": "1"}}}
    assert ("subject.identifier", "assigning_authority") in [
        (i.path, i.code) for i in fhir.validate(bad)]
    good = {**bad, "subject": {"reference": "Patient/abc"}}
    assert not [i for i in fhir.validate(good) if i.path.startswith("subject")]
