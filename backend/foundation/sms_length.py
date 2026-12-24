"""How many parts a text message takes (GHE-16 TC35, DEV-873).

A text is sent in one of two encodings. When every character is in the GSM 7-bit alphabet, one
part holds 160 characters (153 each once split, the rest is the joining header); the extension
characters (`^{}\\[~]|€` and form feed) take two places. Any other character (Arabic, Urdu,
Hindi, Chinese, most emoji, and the invisible direction marks a right-to-left text carries) switches
the WHOLE message to UCS-2: 70 per part, 67 once split, and a character outside the basic plane
(most emoji) takes two. A translation can therefore cost three times an English text, or more.

`measure()` says which encoding, how many units and how many parts. A text over MAX_PARTS is
refused when it is queued (TEMPORARY RULE: 3 parts, so an alert never arrives in pieces out of
order on an older phone, and a translation cannot quietly cost five times the English one).
"""
from __future__ import annotations

from dataclasses import dataclass

GSM7 = "gsm7"
UCS2 = "ucs2"
MAX_PARTS = 3

_BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_EXTENDED = set("^{}\\[~]|€\f")
_SINGLE = {GSM7: 160, UCS2: 70}
_SPLIT = {GSM7: 153, UCS2: 67}


@dataclass(frozen=True)
class Length:
    encoding: str          # "gsm7" or "ucs2"
    units: int             # septets for gsm7, UTF-16 code units for ucs2
    parts: int

    def as_dict(self) -> dict[str, object]:
        return {"encoding": self.encoding, "units": self.units, "parts": self.parts}


def measure(text: str) -> Length:
    if all(c in _BASIC or c in _EXTENDED for c in text):
        encoding = GSM7
        units = sum(2 if c in _EXTENDED else 1 for c in text)
    else:
        encoding = UCS2
        units = sum(2 if ord(c) > 0xFFFF else 1 for c in text)
    if units == 0:
        return Length(encoding, 0, 0)
    if units <= _SINGLE[encoding]:
        return Length(encoding, units, 1)
    return Length(encoding, units, -(-units // _SPLIT[encoding]))


def fits(text: str) -> bool:
    return measure(text).parts <= MAX_PARTS
