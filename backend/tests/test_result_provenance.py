# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""A correction supersedes with provenance; the original stays traceable (GHE-13 T-30, DEV-605).

Every version of a result keeps where it came from: how (FHIR, HL7 v2, the partner app), who sent
it, the message's delivery id and the SHA-256 of the exact bytes received. A correction moves the
replaced version, with its source, to the read-only history, and the doctor's result carries a FHIR
Provenance for every version, each correction naming the version it revises."""
import hashlib

import pytest

from foundation import fhir
from tests.test_exchange import (
    _fhir_partner,
    _for_this_patient,
    _report,
    _send_hl7,
    accepted,
    body,
    result,
    step,
    world,  # noqa: F401 - a fixture
)
from tests.test_fhir_api import send_fhir
from tests.test_hl7 import oru

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def test_each_version_keeps_its_source_message_and_the_chain_is_provenance(world):
    _, clinic, lab = world
    sender = _fhir_partner(world)
    order = accepted(clinic, lab)
    first = _report(order, text="Haemoglobin 128 g/L.")
    assert send_fhir(sender, first, "prov-0001").json()["quarantined"] is False
    fixed = _report(order, "rep-902", "corrected", text="Haemoglobin 118 g/L.")
    assert send_fhir(sender, fixed, "prov-0002").json()["quarantined"] is False

    got = body(result(clinic, order))["result"]
    assert got["version"] == 2 and got["summary"] == "Haemoglobin 118 g/L."
    assert got["source"] == {"via": "fhir", "sender": sender["public_id"],
                             "delivery_id": "prov-0002", "digest": sha(fixed)}
    [old] = got["earlier"]                                  # the original, as it was, traceable
    assert old["summary"] == "Haemoglobin 128 g/L." and old["result_ref"] == "rep-901"
    assert old["source"]["delivery_id"] == "prov-0001" and old["source"]["digest"] == sha(first)
    assert old["received_at"]

    v1, v2 = got["provenance"]
    fid = fhir.to_fhir_id(order)
    assert v1["target"] == [{"reference": f"DiagnosticReport/{fid}-v1"}]
    assert v1["activity"]["coding"][0]["code"] == "CREATE"
    assert v1["entity"] == [{"role": "source", "what": {
        "identifier": {"system": fhir.DELIVERY_ID_SYSTEM, "value": "prov-0001"},
        "display": f"fhir sha256:{sha(first)}"}}]
    assert v2["activity"]["coding"][0]["code"] == "UPDATE"
    assert {"role": "revision", "what": {"reference": f"DiagnosticReport/{fid}-v1"}} \
        in v2["entity"]
    assert v2["agent"][0]["who"]["display"] == lab.tenant_name


def test_an_hl7_correction_names_its_hl7_message(world):
    _, clinic, lab = world
    sender = _fhir_partner(world)
    order = accepted(clinic, lab)
    send_fhir(sender, _report(order), "prov-hl7-0001")
    text = _for_this_patient(oru(placer=order, status="C"))
    r = _send_hl7(sender, text, "prov-hl7-0002")
    assert r.json()["quarantined"] is False, r.content
    got = body(result(clinic, order))["result"]
    assert got["source"]["via"] == "hl7v2" and got["source"]["digest"] == sha(text.encode())
    assert got["earlier"][0]["source"]["via"] == "fhir"


def test_a_result_typed_into_the_partner_app_says_so_and_claims_no_message(world):
    _, clinic, lab = world
    order = accepted(clinic, lab)
    assert step(lab, order, "deliver", result_ref="RES-0042", summary="Typed in.",
                flag="normal").status_code == 200
    got = body(result(clinic, order))["result"]
    assert got["source"]["via"] == "partner_app"
    assert "digest" not in got["source"] and "delivery_id" not in got["source"]
    [v1] = got["provenance"]
    assert "entity" not in v1                     # no message to point at, and none invented
