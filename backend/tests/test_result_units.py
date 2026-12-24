# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""Units of measured values and a priority that cannot be read (DEV-868).

GHE-08 AT44: each test's values are filed in the unit two Zoiko people approved; a value in another
unit is converted only by an approved factor, keeping what the lab sent beside it; a missing,
unapproved or unconvertible unit is held in quarantine (reason "unit"), never filed, shown or
released, and is taken in once a rule is approved.

GHE-08 AT23: a flag, range or number that would set priority but cannot be read sets none. The
result is neither made routine nor guessed critical: it goes to the doctor as the order's own
urgency has it, marked "priority could not be read"."""
import json

import pytest

from foundation import fhir
from foundation.cell_context import tenant_transaction
from foundation.errors import ZoikoError
from modules.codemap import api as codemap
from modules.integration.hl7 import to_fhir
from tests.test_api import API
from tests.test_exchange import _send_hl7, body, mails, result, world  # noqa: F401 - a fixture
from tests.test_hl7 import oru
from tests.test_incoming_checks import filed, order, undated
from tests.test_platform import Platform

POTASSIUM = "26604007"          # a valid SNOMED CT concept id, as the other intake tests use


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


db = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def end_to_end(test):
    for mark in db:
        test = mark(test)
    return test


def obx(value="6.8", unit="mmol/L", span="3.5-5.3", flag="", kind="NM"):
    return [f"OBX|1|{kind}|{POTASSIUM}^Potassium^SCT||{value}|{unit}|{span}|{flag}|||F"]


def rule(ctx, unit, target, factor, concept=POTASSIUM):
    """Support proposes and a different safety officer approves one unit rule."""
    with tenant_transaction(ctx):
        codemap.note_unit(concept, unit)
        [row] = [u for u in codemap.list_units() if u["unit"] == unit
                 and u["concept_code"] == concept]
        codemap.propose_unit(rule_ref=row["id"], target_unit=target, factor=factor,
                             by="zsam-actor")
        return codemap.approve_unit(rule_ref=row["id"], by="ziyer-actor")


def held_items(clinic):
    return clinic.get("staff/fhir/quarantine?state=held", subject="boss").json()["items"]


# ------------------------------------------------------------------ the rules (two people)
@pytest.fixture
def platform():
    world = Platform()
    world.sam = world.staff("sam", "R11")
    world.iyer = world.staff("iyer", "R12")
    return world


def step(platform, rule_id, name, subject, **data):
    return platform.client.post(API + f"platform/units/{rule_id}/{name}", json.dumps(data),
                                content_type="application/json",
                                **platform.header(platform.tenant_public_id, subject))


@end_to_end
def test_a_unit_is_listed_once_and_only_an_approved_rule_counts(platform):
    with tenant_transaction(platform.ctx):
        assert codemap.note_unit(POTASSIUM, "mg/dL") is True
        assert codemap.note_unit(POTASSIUM, "mg/dL") is False
        assert codemap.note_unit("not-a-code", "mg/dL") is False
        [row] = codemap.list_units()
        assert (row["unit"], row["seen_count"], row["state"]) == ("mg/dL", 2, "unmapped")
        codemap.propose_unit(rule_ref=row["id"], target_unit="mmol/L", factor="0.2558",
                             by="zsam-actor")
        assert codemap.unit_rules(POTASSIUM) == {"target": "", "factors": {}}  # proposed only
        with pytest.raises(ZoikoError) as own:
            codemap.approve_unit(rule_ref=row["id"], by="zsam-actor")
        assert own.value.code.value == "POLICY_DENIED"
        codemap.approve_unit(rule_ref=row["id"], by="ziyer-actor")
        rules = codemap.unit_rules(POTASSIUM)
    assert rules["target"] == "mmol/L" and str(rules["factors"]["mg/dL"]) == "0.255800000000"


@end_to_end
def test_a_proposal_must_be_sound_and_a_test_has_one_filing_unit(platform):
    rule(platform.ctx, "mmol/L", "mmol/L", 1)
    with tenant_transaction(platform.ctx):
        codemap.note_unit(POTASSIUM, "mEq/L")
        codemap.note_unit(POTASSIUM, "mg/dL")
        rows = {u["unit"]: u["id"] for u in codemap.list_units()}
    for bad in ({"target_unit": "mmol/L", "factor": 0}, {"target_unit": "mmol/L", "factor": "x"},
                {"target_unit": "mmol/L", "factor": -1}, {"target_unit": "", "factor": 1},
                {"target_unit": "mmol per L", "factor": 1},
                {"target_unit": "mEq/L", "factor": 2},          # the same unit is factor 1
                {"target_unit": "g/L", "factor": 1}):           # already filed in mmol/L
        assert step(platform, rows["mEq/L"], "propose", "sam", **bad).status_code == 422, bad
    ok = step(platform, rows["mEq/L"], "propose", "sam", target_unit="mmol/L", factor="1")
    assert ok.status_code == 200 and ok.json()["unit"]["state"] == "proposed"
    assert step(platform, rows["mEq/L"], "approve", "sam").status_code == 403  # support cannot
    assert step(platform, rows["mg/dL"], "propose", "iyer",
                target_unit="mmol/L", factor="0.2558").status_code == 403
    done = step(platform, rows["mg/dL"], "reject", "iyer", reason="no_equivalent")
    assert done.status_code == 200 and done.json()["unit"]["reject_reason"] == "no_equivalent"
    listed = platform.client.get(API + "platform/units",
                                 **platform.header(platform.tenant_public_id, "sam"))
    assert listed.status_code == 200 and listed.json()["can_propose"] is True


@end_to_end
def test_the_unit_list_is_for_zoiko_staff_only():
    from tests.test_clinician import Practice

    clinic = Practice()
    for who in ("ops", "doc", "pat"):
        assert clinic.get("platform/units", subject=who).status_code == 403


# ------------------------------------------------------------------ units at the intake (AT44)
@end_to_end
def test_a_value_in_the_approved_unit_is_filed_as_sent(world):
    platform, *_ = world
    clinic, sender, request_id = order(world)
    rule(platform.ctx, "mmol/L", "mmol/L", 1)
    r = _send_hl7(sender, undated(placer=request_id, obx=obx(flag="N")), "unit-same-001")
    assert r.json()["quarantined"] is False, r.content
    [v] = filed(clinic, request_id)["values"]
    assert (v["value"], v["unit"], v["low"], v["high"]) == (6.8, "mmol/L", 3.5, 5.3)
    assert "sent_value" not in v


@end_to_end
def test_a_value_in_another_unit_is_converted_only_by_an_approved_factor_and_keeps_the_original(
        world):
    platform, *_ = world
    clinic, sender, request_id = order(world)
    rule(platform.ctx, "mmol/L", "mmol/L", 1)
    rule(platform.ctx, "mg/dL", "mmol/L", "0.2558")
    r = _send_hl7(sender, undated(placer=request_id, obx=obx("26.6", "mg/dL", "13.7-20.7", "H")),
                  "unit-conv-001")
    assert r.json()["quarantined"] is False, r.content
    [v] = filed(clinic, request_id)["values"]
    assert (v["value"], v["unit"]) == (6.80428, "mmol/L")
    assert (v["sent_value"], v["sent_unit"]) == (26.6, "mg/dL")
    assert (v["low"], v["high"]) == (3.50446, 5.29506)          # the range moves with it


@end_to_end
def test_an_unapproved_unit_is_held_and_taken_in_once_its_conversion_is_approved(world):
    platform, *_ = world
    clinic, sender, request_id = order(world)
    rule(platform.ctx, "mmol/L", "mmol/L", 1)
    r = _send_hl7(sender, undated(placer=request_id, obx=obx("26.6", "mg/dL", "13.7-20.7", "H")),
                  "unit-held-001")
    assert r.json()["quarantined"] is True and r.json()["error"] == "unit", r.content
    assert not filed(clinic, request_id)                    # never filed or shown
    [item] = held_items(clinic)
    assert item["issues"][0]["code"] == "unit" and "mg/dL" in item["issues"][0]["text"]
    # Still held when staff try it again with nothing approved.
    again = clinic.post(f"staff/fhir/quarantine/{item['public_id']}/retry", {}, subject="boss")
    assert again.status_code == 200 and again.json()["item"]["state"] == "held", again.content
    # The unit was listed for review; approving it through the API takes the message in.
    platform.staff("sam", "R11")
    platform.staff("iyer", "R12")
    with tenant_transaction(platform.ctx):
        [row] = [u for u in codemap.list_units() if u["unit"] == "mg/dL"]
    assert row["state"] == "unmapped"
    assert step(platform, row["id"], "propose", "sam", target_unit="mmol/L",
                factor="0.2558").status_code == 200
    done = step(platform, row["id"], "approve", "iyer")
    assert done.status_code == 200 and done.json()["released"] == 1, done.content
    [v] = filed(clinic, request_id)["values"]
    assert (v["value"], v["unit"], v["sent_value"], v["sent_unit"]) == (
        6.80428, "mmol/L", 26.6, "mg/dL")
    [released] = clinic.get("staff/fhir/quarantine?state=released",
                            subject="boss").json()["items"]
    assert released["decision_note"] == "approved unit"


@end_to_end
def test_a_missing_or_rejected_unit_stays_held(world):
    platform, *_ = world
    clinic, sender, request_id = order(world)
    rule(platform.ctx, "mmol/L", "mmol/L", 1)
    r = _send_hl7(sender, undated(placer=request_id, obx=obx(unit="")), "unit-none-001")
    assert r.json()["error"] == "unit", r.content
    with tenant_transaction(platform.ctx):
        codemap.note_unit(POTASSIUM, "mEq/L")
        [row] = [u for u in codemap.list_units() if u["unit"] == "mEq/L"]
        codemap.reject_unit(rule_ref=row["id"], reason="no_equivalent", by="ziyer-actor")
    r = _send_hl7(sender, undated(placer=request_id, obx=obx(unit="mEq/L")), "unit-rej-001")
    assert r.json()["error"] == "unit", r.content
    assert not filed(clinic, request_id) and len(held_items(clinic)) == 2


@end_to_end
def test_a_test_with_no_approved_unit_is_listed_and_held_only_when_strict(world, settings):
    platform, *_ = world
    clinic, sender, request_id = order(world)
    r = _send_hl7(sender, undated(placer=request_id, obx=obx(flag="N")), "unit-open-001")
    assert r.json()["quarantined"] is False, r.content       # as before DEV-868, but listed
    with tenant_transaction(platform.ctx):
        assert [(u["unit"], u["state"]) for u in codemap.list_units()] == [("mmol/L", "unmapped")]
    settings.ZOIKO_UNITS_STRICT = True
    r = _send_hl7(sender, undated(placer=request_id, obx=obx("7.1", flag="H"), status="C"),
                  "unit-strict-01")
    assert r.json()["error"] == "unit", r.content
    assert filed(clinic, request_id)["values"][0]["value"] == 6.8   # the earlier one stands


# ------------------------------------------------------------------ priority not read (AT23)
def test_a_value_flag_nobody_can_read_is_marked_and_critical_still_wins():
    def value_flag(flags):
        return fhir.values_of(to_fhir(oru(obx=obx(flag=flags))))[0]["flag"]

    assert value_flag("H") == "high" and value_flag("") == ""
    assert value_flag("PANIC") == "unreadable"
    assert value_flag("PANIC~HH") == "critical"
    assert value_flag("N~PANIC") == "unreadable"         # a known code beside does not hide it


def test_a_number_or_range_that_cannot_be_read_sets_no_priority():
    text = to_fhir(oru(obx=obx(value="6,8", flag="N")))
    [o] = fhir.observations_of(text)
    assert o["valueString"] == "6,8 mmol/L"              # kept as sent, never shown bare
    assert fhir.rating_of(text) is None
    assert fhir.values_of(text)[0]["flag"] == "unreadable"
    assert fhir.rating_of(to_fhir(oru(obx=obx(span="3.5 to 5.3", flag="N")))) is None
    bounded = to_fhir(oru(obx=obx(span="<5.3", flag="N")))
    assert fhir.observations_of(bounded)[0]["referenceRange"] == [{"high": {"value": 5.3}}]
    assert fhir.rating_of(bounded) == "normal"
    assert fhir.validate(bounded, profile=fhir.UK_CORE) == []
    # A text value is not a number the lab promised: nothing to mark.
    assert fhir.rating_of(to_fhir(oru(obx=obx(value="Haemolysed", unit="", span="",
                                                 kind="ST")))) == "unrated"


@end_to_end
def test_an_unreadable_priority_goes_to_the_doctor_by_the_orders_urgency_marked_for_a_person(
        world):
    from modules.evidence.models import AuditEvent

    clinic, sender, request_id = order(world)
    r = _send_hl7(sender, undated(placer=request_id, obx=obx(flag="PANIC")), "prio-unread-001")
    assert r.json()["quarantined"] is False and r.json()["priority"] == "not_read", r.content
    got = filed(clinic, request_id)
    assert got["flag"] == "unreadable"                   # neither "normal" nor "critical"
    assert got["values"][0]["flag"] == "unreadable"
    assert mails("critical_result") == []                # no critical alert is guessed
    listed = clinic.get("exchange/requests", subject="doc").json()
    rows = listed.get("items") or listed.get("requests") or []
    [mine] = [x for x in rows if x["id"] == request_id]
    assert mine["result_flag"] == "unreadable" and mine["urgency"] == "routine"
    with tenant_transaction(clinic.clinic.ctx):
        assert AuditEvent.objects.filter(action="integration.fhir_priority_not_read",
                                         object_ref=request_id).count() == 1


@end_to_end
def test_an_unreadable_number_is_delivered_marked_and_a_critical_flag_still_alerts(world):
    clinic, sender, request_id = order(world)
    r = _send_hl7(sender, undated(placer=request_id, obx=obx(value=">9", flag="N")),
                  "prio-number-001")
    assert r.json()["quarantined"] is False, r.content
    got = filed(clinic, request_id)
    assert got["flag"] == "unreadable" and got["values"][0]["value"] == ">9 mmol/L"
    r = _send_hl7(sender, undated(placer=request_id, obx=obx(value=">9", flag="HH"),
                                  status="C"), "prio-number-002")
    assert r.json()["quarantined"] is False, r.content
    assert filed(clinic, request_id)["flag"] == "critical"
    assert len(mails("critical_result")) == 1
