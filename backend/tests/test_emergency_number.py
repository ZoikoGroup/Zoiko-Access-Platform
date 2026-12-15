"""The local emergency number a patient sees (GHE-08 AT47, DEV-185): only from a signed, current
country pack for the clinic's country; never invented, never guessed between disagreeing packs."""
import json

import pytest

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


# ------------------------------------------------------------------ AT47 (DEV-654)
SAMARITANS = {"label": "Samaritans (any time, free)", "number": "116123"}
NHS_111 = {"label": "NHS 111 (urgent, not an emergency)", "number": "111"}


def with_alternatives(items, number_="999"):
    manifest = with_number(number_)
    manifest["settings"]["emergency_alternatives"] = items
    return manifest


def alternatives(p):
    r = p.get("my/emergency", subject="pat")
    assert r.status_code == 200, r.content
    return json.loads(r.content)["alternatives"]


def test_a_patient_sees_the_approved_alternatives_in_the_packs_order(world, p):
    assert alternatives(p) == []
    signed(world, ref="gb-care-navigation", manifest=with_alternatives([NHS_111, SAMARITANS]))
    set_country(world, p, "GB")
    assert alternatives(p) == [NHS_111, SAMARITANS]


def test_alternatives_stop_with_the_pack_and_a_contradicting_list_is_not_signed(world, p):
    pack = signed(world, ref="gb-one", manifest=with_alternatives([NHS_111]))
    set_country(world, p, "GB")
    assert alternatives(p) == [NHS_111]
    assert refused_signing(world, "gb-two", with_alternatives([SAMARITANS])) == [
        "conflict.emergency_alternatives"]
    step(world, pack, "suspend", "iyer", note="Regulator query")
    assert alternatives(p) == []                                  # the one in force is gone
    signed(world, ref="gb-three", manifest=with_alternatives([SAMARITANS]))
    assert alternatives(p) == [SAMARITANS]


@pytest.mark.parametrize("bad", [
    [{"label": "Crisis line", "number": "call us"}],               # not a number
    [{"label": "<b>Crisis</b>", "number": "116123"}],             # markup
    [{"label": "OK", "number": "116123"}],                         # label too short
    [{"label": "Crisis line", "number": "116123", "note": "x"}],   # an unknown key
    [NHS_111] * 6,                                                 # too many
    "116123",
])
def test_an_alternative_must_be_a_short_label_and_a_real_number(bad):
    from foundation.errors import ZoikoError
    from modules.jurisdiction.manifest import normalize

    with pytest.raises(ZoikoError) as refused:
        normalize(with_alternatives(bad))
    assert list(refused.value.fields) == ["settings.emergency_alternatives"]
