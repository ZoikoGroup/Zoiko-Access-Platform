"""The local emergency number a patient sees (GHE-08 AT47, DEV-185): only from a signed, current
country pack for the clinic's country; never invented, never guessed between disagreeing packs."""
import json

import pytest

from foundation.errors import ZoikoError
from modules.jurisdiction.manifest import normalize, ready_to_sign
from modules.trust import api as trust
from tests.test_api import API
from tests.test_clinician import Practice
from tests.test_packs import full, signed, status_of, step, to_review
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def world():
    w = Platform()
    for subject, role in (("sam", "R11"), ("tess", "R11"), ("iyer", "R12"), ("noor", "R12")):
        w.staff(subject, role)
    return w


@pytest.fixture
def p():
    practice = Practice()
    practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return practice


def set_country(world, p, country):
    return world.client.post(
        API + f"platform/customers/{p.clinic.tenant_public_id}/country",
        json.dumps({"country": country}), content_type="application/json",
        **world.header(world.tenant_public_id, "sam"))


def number(p, subject="pat"):
    r = p.get("my/emergency", subject=subject)
    assert r.status_code == 200, r.content
    return json.loads(r.content)["number"]


def with_number(value, days=30):
    return full(days=days, settings={"data_request_days": days, "emergency_number": value,
                                     "default_language": "en-GB", "time_zone": "Europe/London"})


def test_a_patient_sees_the_number_from_a_signed_pack_for_their_clinics_country(world, p):
    signed(world, ref="gb-care-navigation", manifest=with_number("999"))
    set_country(world, p, "GB")
    assert number(p) == "999"


def test_no_country_or_no_pack_means_no_number_is_shown(world, p):
    assert number(p) is None                                     # no country, no pack
    signed(world, ref="gb-care-navigation", manifest=with_number("999"))
    assert number(p) is None                                     # a pack, but no country set
    set_country(world, p, "DE")
    assert number(p) is None                                     # a pack for another country


def test_a_suspended_pack_stops_showing_its_number(world, p):
    pack = signed(world, ref="gb-care-navigation", manifest=with_number("999"))
    set_country(world, p, "GB")
    assert number(p) == "999"
    step(world, pack, "suspend", "iyer", note="Regulator query")
    assert number(p) is None


def test_a_pack_that_states_no_number_shows_none(world, p):
    signed(world, ref="gb-care-navigation", manifest=with_number(""))
    set_country(world, p, "GB")
    assert number(p) is None


def refused_signing(world, ref, manifest):
    """AT-16 (DEV-660): a pack that contradicts one in force cannot be signed at all."""
    pack = to_review(world, ref=ref, manifest=manifest)
    step(world, pack, "approve-legal", "tess")
    r = step(world, pack, "approve-clinical", "iyer")
    assert r.status_code == 422, r.content
    assert status_of(world, pack) == "expert_review"
    return json.loads(r.content)["fields"]


def test_a_pack_that_contradicts_the_number_in_force_is_not_signed_but_one_that_agrees_is(world, p):
    signed(world, ref="gb-one", manifest=with_number("999"))
    set_country(world, p, "GB")
    assert number(p) == "999"
    assert refused_signing(world, "gb-two", with_number("112")) == ["conflict.emergency_number"]
    assert number(p) == "999"                                    # the patient's number stands
    signed(world, ref="gb-three", manifest=with_number("999"))
    assert number(p) == "999"


def test_only_patients_ask_for_it(p):
    for who in ("ops", "doc", "boss"):
        assert p.get("my/emergency", subject=who).status_code == 403


# ------------------------------------------- approved alternatives (GHE-08 AT47, DEV-606)
CRISIS = {"name": "Crisis line (example)", "phone": "116 123"}
HOSPITAL = {"name": "City Hospital emergency department", "phone": "+44 20 7946 0000"}


def with_others(others, clinical="PROVIDED"):
    manifest = with_number("999")
    manifest["settings"]["emergency_alternatives"] = others
    manifest["evidence"] = {**manifest["evidence"], "clinical": clinical}
    return manifest


def others(p):
    return json.loads(p.get("my/emergency", subject="pat").content)["alternatives"]


def test_a_patient_sees_the_approved_alternatives_of_a_signed_pack(world, p):
    signed(world, ref="gb-care-navigation", manifest=with_others([CRISIS, HOSPITAL]))
    assert others(p) == []                                       # no country set yet
    set_country(world, p, "GB")
    assert others(p) == [CRISIS, HOSPITAL]


def test_alternatives_stop_with_their_pack_and_differing_lists_give_none(world, p):
    pack = signed(world, ref="gb-one", manifest=with_others([CRISIS]))
    set_country(world, p, "GB")
    signed(world, ref="gb-two", manifest=with_number("999"))     # lists nobody: no disagreement
    assert others(p) == [CRISIS]
    signed(world, ref="gb-three", manifest=with_others([HOSPITAL]))
    assert others(p) == []                                       # two lists: guess neither
    step(world, pack, "suspend", "iyer", note="Regulator query")
    assert others(p) == [HOSPITAL]


def test_a_list_needs_clinical_evidence_and_a_pack_without_one_keeps_its_fingerprint():
    plain = normalize(with_number("999"))
    assert normalize(with_others([], clinical="NOT_APPLICABLE_REVIEW_NEEDED")) == plain
    assert "emergency_alternatives" not in plain["settings"]
    unapproved = normalize(with_others([CRISIS], clinical="NOT_APPLICABLE_REVIEW_NEEDED"))
    assert "evidence.clinical" in ready_to_sign(unapproved)
    assert ready_to_sign(normalize(with_others([CRISIS]))) == []


@pytest.mark.parametrize("given", [
    "116123", [CRISIS] * 2, [{"name": "x", "phone": "116123"}],
    [{"name": "A line", "phone": "call"}],
    [{"name": "A <b>line</b>", "phone": "116123"}],
    [{**CRISIS, "url": "https://example.org"}],
    [{"name": "A line", "phone": "1"}],
    [{"name": f"Line {i}", "phone": f"11{i}"} for i in range(6)],
])
def test_a_bad_list_is_refused(given):
    with pytest.raises(ZoikoError) as refused:
        normalize(with_others(given))
    assert refused.value.fields == ("settings.emergency_alternatives",)
