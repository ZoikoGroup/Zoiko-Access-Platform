"""GHE-16 TC35 (DEV-628): a text in a non-Latin script is counted in Unicode parts (70, 67 once
split), not 160; a translation too long for three parts goes in approved English instead. The
Urdu here is test-only wording, not approved text."""
from typing import Any

import pytest

from foundation import message_locales as locales
from foundation.cell_context import tenant_transaction
from foundation.message_templates import catalogue
from foundation.sms_length import GSM7, MAX_PARTS, UCS2, measure
from foundation.texts import TEMPLATES, queue_text
from tests.test_policy import World

URDU_CODE = "آپ کا کوڈ {code} ہے۔ اسے کسی کو نہ بتائیں۔"


@pytest.mark.parametrize("text,encoding,units,parts", [
    ("", GSM7, 0, 0),
    ("a" * 160, GSM7, 160, 1),
    ("a" * 161, GSM7, 161, 2),
    ("a" * 306, GSM7, 306, 2),
    ("a" * 307, GSM7, 307, 3),
    ("€" * 80, GSM7, 160, 1),                 # an extension character takes two places
    ("[a]" * 41, GSM7, 205, 2),
    ("é ñ ü Ä Ø £", GSM7, 11, 1),              # in the GSM alphabet
    ("ا" * 70, UCS2, 70, 1),                   # Arabic script
    ("ا" * 71, UCS2, 71, 2),
    ("ا" * 135, UCS2, 135, 3),
    ("a" * 69 + "😀", UCS2, 71, 2),            # an emoji outside the basic plane takes two
    ("‏" + "a" * 69, UCS2, 70, 1),             # one direction mark makes it all Unicode
    ("ç", UCS2, 1, 1),                         # lower-case c-cedilla is not in the alphabet
])
def test_measure(text, encoding, units, parts):
    found = measure(text)
    assert (found.encoding, found.units, found.parts) == (encoding, units, parts)


def test_every_english_text_is_one_standard_part_at_its_longest():
    for key, (wording, variables) in TEMPLATES.items():
        found = measure(wording.format(**{name: "8" * 8 for name in variables}))
        assert found.encoding == GSM7 and found.parts == 1, key


@pytest.fixture
def urdu(monkeypatch):
    monkeypatch.setattr(locales, "AVAILABLE", ("en", "ur"))
    monkeypatch.setattr(locales, "EMAILS", {})
    monkeypatch.setattr(locales, "TEXTS", {"ur": {"code": URDU_CODE}})


def test_the_approval_screen_shows_the_parts(urdu):
    every: list[Any] = catalogue()
    rows = {r["key"]: r for r in every if r["channel"] == "text"}
    assert rows["code"]["length"]["encoding"] == GSM7 and rows["code"]["length"]["parts"] == 1
    urdu_row = rows["code:ur"]["length"]
    assert urdu_row["encoding"] == UCS2 and urdu_row["fits"] is True
    assert urdu_row["max_parts"] == MAX_PARTS


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("rls_probe")
def test_a_translation_that_fits_is_sent_as_it_is(urdu):
    world = World()
    with tenant_transaction(world.ctx):
        text = queue_text(kind="code", to_number="+447700900123", template="code",
                          values={"code": "482913"}, language="ur")
    assert text.template == "code:ur" and measure(text.body).encoding == UCS2


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("rls_probe")
def test_a_translation_too_long_for_three_parts_goes_in_english(monkeypatch, caplog):
    long_urdu = "آپ کا کوڈ {code} ہے۔ " + "ا" * 220
    monkeypatch.setattr(locales, "AVAILABLE", ("en", "ur"))
    monkeypatch.setattr(locales, "TEXTS", {"ur": {"code": long_urdu}})
    row: Any = next(r for r in catalogue() if r["key"] == "code:ur")
    assert row["length"]["fits"] is False and row["length"]["parts"] > MAX_PARTS
    world = World()
    with tenant_transaction(world.ctx):
        text = queue_text(kind="code", to_number="+447700900123", template="code",
                          values={"code": "482913"}, language="ur")
    assert text.template == "code" and text.body == TEMPLATES["code"][0].format(code="482913")
    assert "too long" in caplog.text and "482913" not in caplog.text
