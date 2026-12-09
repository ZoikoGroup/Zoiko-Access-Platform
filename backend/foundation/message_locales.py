"""Translations of the approved emails and texts (DEV-408; the screens' side is DEV-402).

English is the SOURCE: its wording lives in foundation/message_templates.py (emails) and
foundation/texts.py (texts), and its versions and approvals are exactly as before. Every other
language is listed here, key by key, and is used only when:
  * the language is in AVAILABLE (switched on, here, by a reviewed code change),
  * that message has a translation, and
  * the translation has exactly the same gaps ({link}, {code}...) as the English one.
Otherwise the English message is sent: a person is never left without a message.

A translated message is its own template for approval: key "<key>:<language>", with its own
version (a fingerprint of the translated wording), so it is HELD until a safety officer and a
privacy reviewer have approved that exact wording (DEV-386). Health wording needs an approved
translator; machine translation is not allowed for clinical text (DEV-402).

Gaps that are themselves English text from the code (a notice's headline, "switched on", a
digest's lines) stay English inside a translated message until those are translated too.
"""
from __future__ import annotations

import re

SOURCE = "en"
# Languages messages may be sent in. English only for now (decided 27 November 2026).
AVAILABLE: tuple[str, ...] = (SOURCE,)

# language -> email key -> (subject, body)
EMAILS: dict[str, dict[str, tuple[str, str]]] = {}
# language -> text key -> wording
TEXTS: dict[str, dict[str, str]] = {}

# Languages written right to left (GHE-16 TC35, DEV-448). In a message in one of them each value
# (a name, a link, a code, a time) is isolated so it keeps its own order inside the sentence, and
# every line starts with a right-to-left mark so a mail or text app lays it out from the right
# even when a line begins with a number or a link. A message that falls back to English is left
# as it is.
RTL: frozenset[str] = frozenset({"ar", "he", "fa", "ur", "ps", "yi", "dv", "ckb", "sd", "ug"})
FIRST_STRONG_ISOLATE, POP_ISOLATE, RTL_MARK = "\u2068", "\u2069", "\u200f"


def is_rtl(language: str) -> bool:
    return language.lower() in RTL


def isolate(value: str) -> str:
    return f"{FIRST_STRONG_ISOLATE}{value}{POP_ISOLATE}"


def mark_rtl(text: str) -> str:
    """Every line starts right to left (an empty line stays empty)."""
    return "\n".join(RTL_MARK + line if line else line for line in text.split("\n"))


_GAP = re.compile(r"\{([a-z_]+)\}")
_CODE = re.compile(r"^[a-z]{2,3}$")


def language_of(value: object) -> str:
    """The language a message goes out in: "en-GB" or "EN_gb" mean "en"; anything not switched
    on (or nothing at all) means English."""
    if not isinstance(value, str):
        return SOURCE
    code = re.split(r"[-_]", value.strip().lower(), maxsplit=1)[0]
    return code if _CODE.match(code) and code in AVAILABLE else SOURCE


def gaps(*wording: str) -> set[str]:
    return {name for text in wording for name in _GAP.findall(text)}


def email_translation(key: str, language: str, source_gaps: set[str]) -> tuple[str, str] | None:
    """The translated (subject, body), if there is a usable one."""
    if language == SOURCE:
        return None
    found = EMAILS.get(language, {}).get(key)
    if found is None or gaps(*found) != source_gaps:
        return None
    return found


def text_translation(key: str, language: str, source_gaps: set[str]) -> str | None:
    if language == SOURCE:
        return None
    found = TEXTS.get(language, {}).get(key)
    if found is None or gaps(found) != source_gaps:
        return None
    return found


def translated_keys() -> list[tuple[str, str, str]]:
    """(channel, key, language) for every translation in a switched-on language."""
    out = [("email", key, lang) for lang in AVAILABLE if lang != SOURCE
           for key in EMAILS.get(lang, {})]
    out += [("text", key, lang) for lang in AVAILABLE if lang != SOURCE
            for key in TEXTS.get(lang, {})]
    return out
