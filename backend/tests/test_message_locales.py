"""Emails and texts in the recipient's language (DEV-408). English is the source and keeps its
versions and approvals; a translation is its own template, approved on its own wording, used only
in a switched-on language and only when its gaps match English; otherwise English is sent."""
import pytest

from foundation import message_locales as locales
from foundation import message_templates as templates
from foundation.cell_context import tenant_transaction
from foundation.mail import queue_email
from foundation.models import MailState
from foundation.texts import queue_text
from modules.trust import api as trust
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

LINK = {"link": "https://app.test/?action=verify&token=abc"}
WELSH_SUBJECT = "Cadarnhewch eich e-bost ar gyfer Zoiko Access"
WELSH_BODY = "Helo,\n\nAgorwch y ddolen hon i gadarnhau eich cyfeiriad e-bost:\n\n{link}\n"


@pytest.fixture(autouse=True)
def gating(settings):
    settings.ZOIKO_TEMPLATE_GATING = "enforce"


@pytest.fixture
def welsh(monkeypatch):
    """A test-only Welsh translation of one email and one text, with Welsh switched on."""
    monkeypatch.setattr(locales, "AVAILABLE", ("en", "cy"))
    monkeypatch.setattr(locales, "EMAILS", {"cy": {"verify_email": (WELSH_SUBJECT, WELSH_BODY)}})
    monkeypatch.setattr(locales, "TEXTS", {
        "cy": {"code": "Eich cod Zoiko Access yw {code}. Peidiwch byth a'i rannu."}})


def test_the_language_is_read_loosely_and_only_switched_on_languages_count(welsh):
    assert locales.language_of("cy") == "cy"
    assert locales.language_of("CY-gb") == "cy"
    assert locales.language_of("cy_GB") == "cy"
    assert locales.language_of("fr") == "en"           # not switched on
    assert locales.language_of("") == "en"
    assert locales.language_of(None) == "en"
    assert locales.language_of("../../etc") == "en"


def test_english_keeps_its_versions_exactly():
    for key, t in templates.EMAIL_TEMPLATES.items():
        assert templates.localized(key, "en").version == t.version
        assert templates.localized(key, "cy").version == t.version     # Welsh is not switched on


def test_a_translated_email_is_its_own_template_and_is_held_until_its_wording_is_approved(welsh):
    world = World()
    with tenant_transaction(world.ctx):
        welsh_mail = queue_email(kind="verify_email", to_address="a@example.org", values=LINK,
                                 language="cy-GB")
        english = queue_email(kind="verify_email", to_address="b@example.org", values=LINK)
    assert welsh_mail.template_key == "verify_email:cy" and welsh_mail.kind == "verify_email"
    assert welsh_mail.subject == WELSH_SUBJECT and LINK["link"] in welsh_mail.body
    assert welsh_mail.template_version != english.template_version
    assert english.template_key == "verify_email"
    assert welsh_mail.state == MailState.HELD                        # nobody approved the Welsh
    rows = {(r["channel"], r["key"]): r for r in templates.catalogue()}
    assert rows[("email", "verify_email:cy")]["language"] == "cy"
    assert rows[("email", "verify_email:cy")]["version"] == welsh_mail.template_version


def test_a_translation_with_different_gaps_is_never_used(welsh, monkeypatch):
    monkeypatch.setattr(locales, "EMAILS", {"cy": {"verify_email": (WELSH_SUBJECT, "Dim dolen.")}})
    world = World()
    with tenant_transaction(world.ctx):
        sent = queue_email(kind="verify_email", to_address="a@example.org", values=LINK,
                           language="cy")
    assert sent.template_key == "verify_email" and LINK["link"] in sent.body   # English instead
    assert ("email", "verify_email:cy") not in {
        (r["channel"], r["key"]) for r in templates.catalogue()}


def test_a_translated_text_is_its_own_template_too(welsh):
    world = World()
    with tenant_transaction(world.ctx):
        text = queue_text(kind="phone_check", to_number="+447700900123", template="code",
                          values={"code": "123456"}, language="cy")
        english = queue_text(kind="phone_check", to_number="+447700900124", template="code",
                             values={"code": "123456"})
    assert text.template == "code:cy" and "123456" in text.body and "Eich cod" in text.body
    assert english.template == "code" and text.template_version != english.template_version


def test_the_patients_chosen_language_is_read_from_their_record():
    world = World()
    with tenant_transaction(world.ctx):
        welsh_speaker = trust.create_person(preferred_language="cy").public_id
        nobody_said = trust.create_person().public_id
        assert trust.preferred_language(person_public_id=welsh_speaker) == "cy"
        assert trust.preferred_language(person_public_id=nobody_said) == ""
        assert trust.preferred_language() == ""


def test_the_administrators_two_step_reset_email_can_be_written():
    _, subject, body = templates.render_email(
        "two_step_changed", {"what": "reset by an administrator"})
    assert "reset by an administrator" in subject and "reset by an administrator" in body


# ------------------------------------------------------------------ the patient chooses (DEV-410)
@pytest.fixture
def web(settings):
    from tests.test_api import Web

    class WebWithPatient(Web):
        person_ref = ""                         # the patient's person reference, set below

    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    w = WebWithPatient()
    _, w.person_ref = w.patient("pat")
    w.staff("desk")
    return w


def test_a_patient_chooses_a_language_messages_can_be_sent_in(web, welsh):
    import json

    got = json.loads(web.get("my/language", subject="pat").content)
    assert got["language"] == "" and {"code": "cy", "name": "Cymraeg (Welsh)"} in got["available"]
    assert json.loads(web.post("my/language", {"language": "cy"}, subject="pat").content)[
        "language"] == "cy"
    with tenant_transaction(web.clinic.ctx):
        assert trust.preferred_language(person_public_id=web.person_ref) == "cy"
    assert web.post("my/language", {"language": "fr"}, subject="pat").status_code == 422
    assert web.post("my/language", {"language": 7}, subject="pat").status_code == 422
    assert web.get("my/language", subject="desk").status_code == 403      # patients only
