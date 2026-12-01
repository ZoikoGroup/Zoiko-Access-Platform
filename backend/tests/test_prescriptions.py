"""Prescriptions to a pharmacy the patient chose (DEV-405)."""

import pytest

from foundation.cell_context import tenant_transaction
from modules.exchange.controlled_drugs import is_controlled
from modules.trust import api as trust
from tests.test_clinician import Practice
from tests.test_exchange import Partner, body, give_profile, review_result, step
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

AMOXICILLIN = {"code": "372687004", "name": "Amoxicillin 500mg capsules", "dose": "500 mg",
               "directions": "One capsule three times a day", "quantity": 21, "unit": "capsule",
               "days": 7}
PARACETAMOL = {"code": "387517004", "name": "Paracetamol 500mg tablets", "dose": "1 g",
               "directions": "Two tablets up to four times a day", "quantity": 32,
               "unit": "tablet"}


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def rx():
    """Zoiko's platform, a clinic whose doctor "doc" treats the patient, a lab, two pharmacies."""
    platform = Platform()
    clinic = Practice()
    with tenant_transaction(clinic.clinic.ctx):
        trust.ensure_care_relationship(
            actor_public_id=clinic.doc, person_public_id=clinic.person,
            basis=trust.CareBasis.CARE_TEAM, organization_ref=clinic.clinic.org, by="system")
    return platform, clinic, Partner("R05", "lab1"), Partner("R06", "rx1"), Partner("R06", "rx2")


def nominate(clinic, pharmacy, subject="pat"):
    return clinic.post("exchange/nomination", {"patient": clinic.person,
                                               "pharmacy": pharmacy.tenant_public_id},
                       subject=subject)


def prescribe(clinic, subject="doc", **over):
    fields = {"patient": clinic.person, "items": [AMOXICILLIN, PARACETAMOL],
              "legal_kind": "eps", "legal_ref": "8F2C1A-A83008-5E1B6Y", **over}
    return clinic.post("clinician/prescriptions", fields, subject=subject)


def agree(clinic, request_id, pharmacy=None):
    extra = {"pharmacy": pharmacy.tenant_public_id} if pharmacy else {}
    return clinic.post(f"exchange/mine/{request_id}/agree", extra, subject="pat")


def sent(clinic, pharmacy):
    """Nominated, prescribed and agreed: ready for the pharmacy."""
    assert nominate(clinic, pharmacy).status_code == 200
    r = prescribe(clinic)
    assert r.status_code == 201, r.content
    request_id = body(r)["request"]["id"]
    give_profile(clinic)
    assert agree(clinic, request_id).status_code == 200
    return request_id


# ------------------------------------------------------------------ choosing a pharmacy
def test_the_patient_sees_only_pharmacies_and_nominates_one(rx):
    _, clinic, lab, pharmacy, _ = rx
    listed = body(clinic.get("exchange/pharmacies", subject="pat"))["pharmacies"]
    ids = {p["id"] for p in listed}
    assert pharmacy.tenant_public_id in ids and lab.tenant_public_id not in ids
    assert nominate(clinic, lab).status_code == 422                     # a lab is not a pharmacy
    got = body(nominate(clinic, pharmacy))["nomination"]
    assert got["pharmacy"] == pharmacy.tenant_public_id
    read = clinic.get(f"exchange/nomination?patient={clinic.person}", subject="pat")
    assert body(read)["nomination"]["pharmacy"] == pharmacy.tenant_public_id
    # the treating doctor may see where prescriptions go; the desk may not choose for the patient
    shown = clinic.get(f"exchange/nomination?patient={clinic.person}", subject="doc")
    assert body(shown)["nomination"]["pharmacy"] == pharmacy.tenant_public_id
    assert nominate(clinic, pharmacy, subject="ops").status_code == 404


# ------------------------------------------------------------------ the whole way
def test_a_prescription_goes_to_the_nominated_pharmacy_and_comes_back_dispensed(rx):
    _, clinic, _, pharmacy, other = rx
    assert nominate(clinic, pharmacy).status_code == 200
    made = prescribe(clinic)
    assert made.status_code == 201, made.content
    req = body(made)["request"]
    assert req["partner_ref"] == pharmacy.tenant_public_id and req["prescription"] is True
    assert req["label"] == "Prescription, 2 items" and req["token"].startswith("RX-")
    rid = req["id"]

    # nothing about the patient, and no items, before the patient agrees
    incoming = body(pharmacy.call("get", "exchange/incoming"))["requests"]
    assert incoming[0]["identity"] is None
    assert pharmacy.call("get", f"exchange/incoming/{rid}/prescription").status_code == 409
    give_profile(clinic)
    assert agree(clinic, rid).status_code == 200

    seen = body(pharmacy.call("get", f"exchange/incoming/{rid}/prescription"))["prescription"]
    assert [i["name"] for i in seen["items"]] == [AMOXICILLIN["name"], PARACETAMOL["name"]]
    assert seen["legal_kind"] == "eps" and seen["legal_ref"] == "8F2C1A-A83008-5E1B6Y"
    assert other.call("get", f"exchange/incoming/{rid}/prescription").status_code == 404

    assert step(pharmacy, rid, "accept").status_code == 200
    report = {"dispense_ref": "DSP-0001", "items": [
        {"item": 0, "status": "supplied"},
        {"item": 1, "status": "part_supplied", "quantity": 16, "reason": "out_of_stock"}]}
    early = pharmacy.call("post", f"exchange/incoming/{rid}/dispense", report)
    assert early.status_code == 409                                       # start first
    assert step(pharmacy, rid, "start").status_code == 200
    done = pharmacy.call("post", f"exchange/incoming/{rid}/dispense", report)
    assert done.status_code == 200, done.content
    assert body(done)["request"]["state"] == "result_available"
    assert body(done)["request"]["dispense"] == "partial"

    doc_view = body(clinic.get(f"exchange/requests/{rid}/prescription", subject="doc"))
    rx_view = doc_view["prescription"]
    assert rx_view["outcome"] == "partial"
    assert rx_view["dispense"][1] == {"item": 1, "status": "part_supplied", "quantity": 16,
                                      "reason": "out_of_stock", "supplied_code": "",
                                      "supplied_name": ""}
    assert rx_view["request"]["result_flag"] == "abnormal"               # not all supplied
    assert review_result(clinic, rid).status_code == 200

    mine = body(clinic.get(f"exchange/mine/{rid}/prescription", subject="pat"))["prescription"]
    assert mine["outcome"] == "partial" and "legal_ref" not in mine
    assert mine["pharmacy"] and len(mine["items"]) == 2
    patient_list = body(clinic.get("exchange/mine", subject="pat"))["requests"]
    assert patient_list[0]["prescription"] is True and patient_list[0]["dispense"] == "partial"


def test_without_a_nomination_the_prescription_waits_for_the_patient_to_choose(rx):
    _, clinic, _, pharmacy, other = rx
    made = body(prescribe(clinic))["request"]
    assert made["partner_ref"] == "" and made["state"] == "requested"
    assert body(pharmacy.call("get", "exchange/incoming"))["requests"] == []
    give_profile(clinic)
    refused = agree(clinic, made["id"])
    assert refused.status_code == 422 and b"pharmacy" in refused.content
    assert agree(clinic, made["id"], pharmacy=other).status_code == 200
    assert len(body(other.call("get", "exchange/incoming"))["requests"]) == 1
    assert body(pharmacy.call("get", "exchange/incoming"))["requests"] == []


def test_the_patient_may_send_one_prescription_elsewhere_only_before_agreeing(rx):
    _, clinic, _, pharmacy, other = rx
    rid = sent(clinic, pharmacy)                                  # agreed with the nominated one
    assert agree(clinic, rid, pharmacy=other).status_code == 409  # too late: it saw who they are
    assert nominate(clinic, pharmacy).status_code == 200
    second = body(prescribe(clinic, token="RX-SECOND"))["request"]["id"]
    assert agree(clinic, second, pharmacy=other).status_code == 200
    assert {r["id"] for r in body(other.call("get", "exchange/incoming"))["requests"]} == {second}


# ------------------------------------------------------------------ what may be sent, and by whom
def test_controlled_drugs_uncoded_items_and_too_many_items_are_refused(rx):
    _, clinic, _, pharmacy, _ = rx
    nominate(clinic, pharmacy)
    morphine = {**AMOXICILLIN, "code": "373529000", "name": "Morphine sulfate 10mg/5ml solution"}
    r = prescribe(clinic, items=[AMOXICILLIN, morphine])
    assert r.status_code == 422 and b"controlled_drug" in r.content
    assert prescribe(clinic, items=[{**AMOXICILLIN, "code": "718-7"}]).status_code == 422
    assert prescribe(clinic, items=[AMOXICILLIN] * 5).status_code == 422
    assert prescribe(clinic, items=[]).status_code == 422
    assert prescribe(clinic, items=[{**AMOXICILLIN, "quantity": 0}]).status_code == 422
    assert prescribe(clinic, items=[{**AMOXICILLIN, "extra": "x"}]).status_code == 422
    assert prescribe(clinic, legal_kind="fax").status_code == 422
    assert prescribe(clinic, legal_ref="").status_code == 422
    assert prescribe(clinic, items=[{**AMOXICILLIN, "directions": "NHS 943 476 5919"}]
                     ).status_code == 422                          # never a national number


def test_only_a_treating_doctor_prescribes(rx):
    _, clinic, _, pharmacy, _ = rx
    nominate(clinic, pharmacy)
    assert prescribe(clinic, subject="ops").status_code == 403      # the desk
    assert prescribe(clinic, subject="doc2").status_code == 403     # not this patient's doctor
    assert prescribe(clinic, subject="pat").status_code == 403


def test_the_pharmacy_reports_every_item_once_with_a_reason_where_needed(rx):
    _, clinic, lab, pharmacy, _ = rx
    rid = sent(clinic, pharmacy)
    step(pharmacy, rid, "accept")
    step(pharmacy, rid, "start")
    path = f"exchange/incoming/{rid}/dispense"
    one = {"item": 0, "status": "supplied"}
    bad = [
        [one],                                                                    # one missing
        [one, {"item": 0, "status": "supplied"}],                                 # twice
        [one, {"item": 1, "status": "not_supplied"}],                             # no reason
        [one, {"item": 1, "status": "supplied", "reason": "other"}],              # reason, all in
        [one, {"item": 1, "status": "part_supplied", "quantity": 32, "reason": "other"}],
        [one, {"item": 1, "status": "supplied", "supplied_code": "323509004"}],  # code, no name
        [one, {"item": 1, "status": "lost"}],
    ]
    for items in bad:
        r = pharmacy.call("post", path, {"dispense_ref": "DSP-0002", "items": items})
        assert r.status_code == 422, items
    assert pharmacy.call("post", path, {"items": [one, one]}).status_code == 422  # no reference
    other_brand = {"item": 1, "status": "supplied", "supplied_code": "323509004",
                   "supplied_name": "Paracetamol 500mg caplets"}
    ok = pharmacy.call("post", path, {"dispense_ref": "DSP-0002", "items": [other_brand, one]})
    assert ok.status_code == 200, ok.content
    assert body(ok)["request"]["dispense"] == "dispensed"
    view = body(clinic.get(f"exchange/requests/{rid}/prescription", subject="doc"))
    assert view["prescription"]["request"]["result_flag"] == "normal"
    # a lab login cannot read or answer a prescription
    assert lab.call("get", f"exchange/incoming/{rid}/prescription").status_code in (403, 404)


def test_the_controlled_drug_check_reads_substance_names_word_by_word():
    assert is_controlled(name="Oxycodone 5mg capsules")
    assert is_controlled(name="Pregabalin 75mg capsules")
    assert is_controlled(name="Buprenorphine 5micrograms/hour patch")
    assert not is_controlled(name="Amoxicillin 500mg capsules")
    assert not is_controlled(name="Paracetamol 500mg tablets")
    assert not is_controlled(name="Codeine linctus")     # Schedule 5: not refused here
