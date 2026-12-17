# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""What a partner's system sends is held when it cannot safely be used (DEV-592): a rating nobody
understands (GHE-08 AT23; since DEV-622 delivered marked "priority could not be read"), a normal
range that cannot be compared with its value (AT44), one report number for two patients
(GHE-13 T-27) and patient numbers from the wrong issuer (GHE-06 AT-11). And a strong match never
overrides a "not the same" from the source (GHE-06 AT-10)."""
import pytest

from foundation import fhir
from foundation.cell_context import tenant_transaction
from modules.crossmatch import api as crossmatch
from modules.crossmatch.models import CaseState, CrossCase
from modules.exchange import api as exchange
from modules.exchange.models import ExchangeRequest
from modules.integration.hl7 import patient_id_authorities, to_fhir
from tests.test_cross_matching import A, B, share, space  # noqa: F401 - a fixture
from tests.test_exchange import (
    _fhir_partner,
    _report,
    _send_hl7,
    accepted,
    body,
    give_email,
    mails,
    result,
    world,  # noqa: F401 - a fixture
)
from tests.test_fhir_api import send_fhir
from tests.test_hl7 import oru


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


db = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def end_to_end(test):
    for mark in db:
        test = mark(test)
    return test


def one_value(flag="", unit="mmol/L", value="6.8", span="3.5-5.3"):
    return [f"OBX|1|NM|26604007^Potassium^SCT||{value}|{unit}|{span}|{flag}|||F"]


def undated(**over):
    """The sample message without its date of birth, so only what is tested differs."""
    return oru(**over).replace("||19800101|F", "|||F")


def rating(text):
    return fhir.rating_of(to_fhir(text))


# ------------------------------------------------------------------ the rating (AT23)
@pytest.mark.parametrize("flag, expected", [
    ("N", "normal"), ("H", "abnormal"), ("HH", "critical"), ("", "unrated"),
    ("HU", None), ("PANIC", None), ("R", None),
    ("PANIC~HH", "critical"),          # a critical flag is never held back
    ("N~PANIC", None)])
def test_a_flag_is_rated_only_when_it_is_understood(flag, expected):
    assert rating(oru(obx=one_value(flag))) == expected


def test_a_message_that_flags_nothing_claims_no_rating():
    sent = to_fhir(oru(obx=one_value("")))
    assert "conclusionCode" not in str(sent)


def concept(code, system=fhir.INTERPRETATION_SYSTEM):
    return {"coding": [{"system": system, "code": code}]}


def test_a_critical_value_makes_the_report_critical_and_a_diagnosis_code_is_no_rating():
    values = {"resourceType": "Bundle", "entry": [
        {"resource": {"resourceType": "DiagnosticReport", "conclusionCode": [concept("N")]}},
        {"resource": {"resourceType": "Observation", "interpretation": [concept("LL")]}}]}
    assert fhir.rating_of(values) == "critical"
    diagnosis = {"conclusionCode": [concept("38341003", fhir.SNOMED)]}
    assert fhir.rating_of(diagnosis) == "unrated"
    assert fhir.rating_of({"conclusionCode": [concept("HU")]}) is None


# ------------------------------------------------------------------ units (AT44)
def observation(value_unit, low_unit, low=3.5, high=5.3):
    return {"resourceType": "Observation", "status": "final",
            "category": [fhir.LAB_VALUE_CATEGORY], "code": concept("26604007", fhir.SNOMED),
            "subject": {"reference": "Patient/p-1"},
            "valueQuantity": {"value": 6.8, **value_unit},
            "referenceRange": [{"low": {"value": low, **low_unit},
                                "high": {"value": high, **low_unit}}]}


@pytest.mark.parametrize("value_unit, range_unit, ok", [
    ({"unit": "mmol/L"}, {"unit": "mmol/L"}, True),
    ({"unit": "mmol/L"}, {}, True),
    ({"unit": "millimole per litre", "code": "mmol/L"}, {"unit": "mmol/L"}, True),
    ({"unit": "mmol/L"}, {"unit": "mg/dL"}, False),
    ({"unit": "x", "code": "mmol/L"}, {"unit": "x", "code": "mg/dL"}, False)])
def test_a_range_in_another_unit_is_refused(value_unit, range_unit, ok):
    issues = fhir.validate(observation(value_unit, range_unit))
    assert (issues == []) is ok, issues


def test_a_range_that_starts_above_its_end_is_refused():
    issues = fhir.validate(observation({"unit": "g/L"}, {"unit": "g/L"}, low=9, high=3))
    assert [i.code for i in issues] == ["business-rule"]


def test_the_issuer_of_a_patient_number_is_read_and_nothing_else():
    assert patient_id_authorities(oru()) == {"nhs"}
    two = oru().replace("999999^^^NHS^NH", "1^^^CityLab&2.16.840&ISO^MR~2^^^Other^MR")
    assert patient_id_authorities(two) == {"citylab", "2.16.840", "other"}
    assert patient_id_authorities(oru().replace("999999^^^NHS^NH", "999999")) == set()


# ------------------------------------------------------------------ end to end
def order(world):
    _, clinic, lab = world
    sender = _fhir_partner(world)
    give_email(clinic, clinic.desk, "desk@clinic.test")
    return clinic, sender, accepted(clinic, lab)


def filed(clinic, request_id):
    return body(result(clinic, request_id)).get("result")


def held(clinic):
    (item,) = clinic.get("staff/fhir/quarantine?state=held", subject="boss").json()["items"]
    return item


@end_to_end
def test_an_unrated_result_is_delivered_as_not_rated_never_as_normal(world):
    clinic, sender, request_id = order(world)
    r = _send_hl7(sender, undated(placer=request_id, obx=one_value("")), "in-unrated-001")
    assert r.status_code == 202 and r.json()["quarantined"] is False, r.content
    assert filed(clinic, request_id)["flag"] == "unrated"
    assert mails("critical_result") == []


@end_to_end
def test_a_rating_nobody_understands_goes_to_the_doctor_marked_for_a_person(world):
    """DEV-622 (GHE-08 AT23) replaces DEV-592's hold: the result reaches the doctor, with no
    priority worked out from it, marked "priority could not be read"."""
    clinic, sender, request_id = order(world)
    r = _send_hl7(sender, undated(placer=request_id, obx=one_value("PANIC")), "in-panic-001")
    assert r.json()["quarantined"] is False and r.json()["priority"] == "not_read", r.content
    assert filed(clinic, request_id)["flag"] == "unreadable"
    assert mails("critical_result") == []


@end_to_end
def test_one_report_number_cannot_be_used_for_another_patient(world):
    platform, _, lab = world
    clinic, sender, first = order(world)
    second = accepted(clinic, lab, token="ORD-0002", label="Chest X-ray")
    assert send_fhir(sender, _report(first, "rep-1"), "in-same-001").json()["quarantined"] is False
    # The same patient's second order may share the number.
    r = send_fhir(sender, _report(second, "rep-1"), "in-same-002")
    assert r.json()["quarantined"] is False, r.content
    third = accepted(clinic, lab, token="ORD-0003", label="Lipids")
    with tenant_transaction(platform.ctx):
        ExchangeRequest.objects.filter(public_id=third).update(person_ref="psn_somebody_else")
        assert exchange.report_number_of_another_patient(third, "rep-1") is True
        assert exchange.report_number_of_another_patient(third, "rep-new") is False
    r = send_fhir(sender, _report(third, "rep-1", flag="AA"), "in-other-001")
    assert r.json()["error"] == "report_number_reused", r.content
    assert not filed(clinic, third) and mails("critical_result") == []


@end_to_end
def test_patient_numbers_from_another_issuer_are_held(world):
    clinic, sender, request_id = order(world)
    (client,) = clinic.get("staff/integrations/partners", subject="boss").json()["clients"]
    path = f"staff/integrations/partners/{client['public_id']}/patient-authority"
    assert clinic.post(path, {"authority": "no\nnewlines"}, subject="boss").status_code == 422
    set_ = clinic.post(path, {"authority": "CityLab"}, subject="boss")
    assert set_.status_code == 200, set_.content
    assert set_.json()["client"]["patient_id_authority"] == "CityLab"
    wrong = _send_hl7(sender, undated(placer=request_id), "in-issuer-001")       # says NHS
    assert wrong.json()["error"] == "wrong_authority", wrong.content
    assert not filed(clinic, request_id) and mails("critical_result") == []
    right = undated(placer=request_id).replace("999999^^^NHS^NH", "42^^^CITYLAB^MR")
    r = _send_hl7(sender, right, "in-issuer-002")
    assert r.json()["quarantined"] is False, r.content


# ------------------------------------------------------------------ matching (AT-10)
@end_to_end
def test_a_strong_match_never_overrides_the_sources_no(space):
    with tenant_transaction(space):
        share(A, "p1")
        (ref,) = share(B, "p9", name="ANNA SMITH", phone="07700 900123")
        assert crossmatch.list_for(A)[0]["factors"] == ["birth_date", "surname", "phone"]
        done = crossmatch.answer(case_ref=ref, customer_ref=B, answer="not_same", by="u2")
        assert done["state"] == CaseState.NOT_SAME
        assert share(B, "p9") == [] and share(A, "p1") == []          # not asked again
        assert CrossCase.objects.count() == 1
        assert CrossCase.objects.get().state == CaseState.NOT_SAME


@end_to_end
def test_a_wrong_patient_is_reported_before_an_unknown_rating(world):
    clinic, sender, request_id = order(world)
    wrong = oru(placer=request_id, obx=one_value("PANIC")).replace("||19800101|F", "||19010101|F")
    r = _send_hl7(sender, wrong, "in-both-001")
    assert r.json()["error"] == "wrong_patient", r.content
