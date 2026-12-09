"""GHE-16 TC35 (DEV-448): a person who chose a right-to-left language. An email or text in that
language keeps every value (a link, a code) in its own order inside the sentence and is laid out
from the right; English, a left-to-right translation, and a message that falls back to English are
sent exactly as before. The Urdu wording here is test-only, not approved text."""
import pytest

from foundation import message_locales as locales
from foundation.cell_context import tenant_transaction
from foundation.mail import queue_email
from foundation.texts import queue_text
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

FSI, PDI, RLM = "⁨", "⁩", "‏"
LINK = {"link": "https://app.test/?action=verify&token=abc123"}
URDU_SUBJECT = "اپنی ای میل کی تصدیق کریں"
URDU_BODY = "السلام علیکم،\n\nاپنی ای میل کی تصدیق کے لیے یہ لنک کھولیں:\n\n{link}\n"
URDU_CODE = "آپ کا کوڈ {code} ہے۔ اسے کسی کو نہ بتائیں۔"
WELSH_CODE = "Eich cod Zoiko Access yw {code}."


@pytest.fixture(autouse=True)
def gating(settings):
    settings.ZOIKO_TEMPLATE_GATING = "enforce"


@pytest.fixture
def urdu(monkeypatch):
    """Urdu (right to left) and Welsh (left to right) switched on, with test-only translations."""
    monkeypatch.setattr(locales, "AVAILABLE", ("en", "ur", "cy"))
    monkeypatch.setattr(locales, "EMAILS", {"ur": {"verify_email": (URDU_SUBJECT, URDU_BODY)}})
    monkeypatch.setattr(locales, "TEXTS", {"ur": {"code": URDU_CODE}, "cy": {"code": WELSH_CODE}})


def test_which_languages_are_right_to_left():
    assert locales.is_rtl("ur") and locales.is_rtl("AR") and locales.is_rtl("he")
    assert not locales.is_rtl("en") and not locales.is_rtl("cy") and not locales.is_rtl("pl")
    assert locales.mark_rtl("a\n\nb") == f"{RLM}a\n\n{RLM}b"            # empty lines stay empty
    assert locales.isolate("07700 900123") == f"{FSI}07700 900123{PDI}"


def test_a_right_to_left_email_isolates_its_link_and_reads_from_the_right(urdu):
    world = World()
    with tenant_transaction(world.ctx):
        mail = queue_email(kind="verify_email", to_address="a@example.org", values=LINK,
                           language="ur-PK")
    assert mail.template_key == "verify_email:ur"
    assert f"{FSI}{LINK['link']}{PDI}" in mail.body                 # the link is whole and in order
    assert mail.subject == RLM + URDU_SUBJECT
    assert all(line.startswith(RLM) for line in mail.body.split("\n") if line)


def test_a_right_to_left_text_isolates_its_code(urdu):
    world = World()
    with tenant_transaction(world.ctx):
        text = queue_text(kind="code", to_number="+447700900123", template="code",
                          values={"code": "482913"}, language="ur")
    assert text.template == "code:ur"
    assert text.body.startswith(RLM) and f"{FSI}482913{PDI}" in text.body


def test_left_to_right_messages_are_untouched(urdu):
    world = World()
    with tenant_transaction(world.ctx):
        welsh = queue_text(kind="code", to_number="+447700900124", template="code",
                           values={"code": "482913"}, language="cy")
        english = queue_email(kind="verify_email", to_address="b@example.org", values=LINK)
    for body in (welsh.body, english.body, english.subject):
        assert not {FSI, PDI, RLM} & set(body)
    assert welsh.body == WELSH_CODE.format(code="482913")


def test_a_right_to_left_language_that_is_not_switched_on_gets_plain_english(monkeypatch):
    monkeypatch.setattr(locales, "EMAILS", {"ur": {"verify_email": (URDU_SUBJECT, URDU_BODY)}})
    world = World()
    with tenant_transaction(world.ctx):
        mail = queue_email(kind="verify_email", to_address="a@example.org", values=LINK,
                           language="ur")
    assert mail.template_key == "verify_email"
    assert not {FSI, PDI, RLM} & set(mail.body + mail.subject)


def test_a_bad_value_is_still_refused_before_anything_is_isolated(urdu):
    from foundation.errors import ZoikoError

    world = World()
    with tenant_transaction(world.ctx), pytest.raises(ZoikoError):
        queue_text(kind="code", to_number="+447700900125", template="code",
                   values={"code": "48‮2913"}, language="ur")   # a hidden direction override
