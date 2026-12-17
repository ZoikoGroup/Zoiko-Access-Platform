"""Emergency wording in the patient's own language (GHE-12 WF-T57, DEV-591): only wording an
approved country pack carries; never translated by the system, never another language instead.

The wording used here is placeholder text, not a translation."""
import json

import pytest

from modules.jurisdiction.manifest import normalize
from tests.test_emergency_number import dev_login, p, set_country, world  # noqa: F401 - fixtures
from tests.test_packs import call, full, make, signed, step

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

AR = "TEST PLACEHOLDER arabic emergency wording"
FR = "TEST PLACEHOLDER french emergency wording"
PROVIDED = {"legal": "PROVIDED", "dpia": "PROVIDED", "cyber": "PROVIDED", "clinical": "PROVIDED"}


def with_wording(texts, language="en-GB", **over):
    over.setdefault("evidence", PROVIDED)
    return full(settings={"data_request_days": 30, "emergency_number": "112",
                          "default_language": language, "time_zone": "Europe/London",
                          "emergency_text": texts}, **over)


def seen(p, language):  # noqa: F811
    r = p.get(f"my/emergency?language={language}", subject="pat")
    assert r.status_code == 200, r.content
    return json.loads(r.content)["text"]


def live(world, p, texts, ref="gb-care-navigation"):  # noqa: F811
    pack = signed(world, ref=ref, manifest=with_wording(texts))
    set_country(world, p, "GB")
    return pack


def test_a_patient_gets_the_approved_wording_in_their_language(world, p):  # noqa: F811
    live(world, p, {"ar": AR, "fr": FR})
    assert seen(p, "ar") == {"language": "ar", "wording": AR}
    assert seen(p, "ar-EG") == {"language": "ar", "wording": AR}
    assert seen(p, "de,fr-CA,ar") == {"language": "fr", "wording": FR}      # their first one


def test_a_language_without_approved_wording_gets_none_never_another(world, p):  # noqa: F811
    live(world, p, {"ar": AR})
    assert seen(p, "de") is None
    assert seen(p, "") is None
    assert seen(p, "not a language") is None


def test_english_first_is_not_overridden_by_a_later_language(world, p):  # noqa: F811
    live(world, p, {"ar": AR})
    assert seen(p, "en-GB,ar") is None          # the app's own English is what they asked for


def test_a_suspended_pack_stops_showing_its_wording(world, p):  # noqa: F811
    pack = live(world, p, {"ar": AR})
    assert seen(p, "ar")
    step(world, pack, "suspend", "iyer", note="Regulator query")
    assert seen(p, "ar") is None


def test_a_pack_whose_wording_contradicts_the_one_in_force_is_not_signed(world, p):  # noqa: F811
    from tests.test_emergency_number import refused_signing

    live(world, p, {"ar": AR})
    assert refused_signing(world, "gb-second", with_wording({"ar": AR + " different"})) == [
        "conflict.emergency_text"]
    assert seen(p, "ar")                                          # the approved wording stands


@pytest.mark.parametrize("bad", [
    {"Arabic": AR}, {"ar-EG": AR}, {"ar": "short"}, {"ar": "x" * 601}, {"ar": 12},
    {"ar": "<b>TEST PLACEHOLDER wording</b>"}, ["ar"],
])
def test_badly_formed_wording_is_refused(world, bad):  # noqa: F811
    r = call(world, "POST", "platform/packs", {
        "pack_ref": "gb-care", "country": "GB", "service": "care_navigation",
        "manifest": {"settings": {"emergency_text": bad}}})
    assert r.status_code == 422, r.content


def test_a_pack_without_wording_keeps_the_same_content_as_before():
    """So the fingerprint and signature of packs already signed still match."""
    assert "emergency_text" not in normalize(full())["settings"]
    assert "emergency_text" not in normalize(with_wording({}))["settings"]


def test_a_non_english_pack_cannot_be_signed_without_wording_in_that_language(world):  # noqa: F811
    pack = make(world, manifest=with_wording({"fr": FR}, language="ar-AE"))
    assert "settings.emergency_text" in pack["missing"]
    assert step(world, pack, "validate").status_code == 422
    ready = make(world, ref="ae-second", manifest=with_wording({"ar": AR}, language="ar-AE"))
    assert ready["missing"] == []


def test_wording_needs_the_clinical_evidence_not_just_a_note_that_it_needs_review(world):  # noqa: F811
    unchecked = {**PROVIDED, "clinical": "NOT_APPLICABLE_REVIEW_NEEDED"}
    pack = make(world, manifest=with_wording({"ar": AR}, evidence=unchecked))
    assert "evidence.clinical" in pack["missing"]
    assert step(world, pack, "validate").status_code == 422
