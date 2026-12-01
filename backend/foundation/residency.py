"""Where patient data may be held and sent (DEV-418, LEAD DECISION of 30 November 2026: the
first release is UK-only; no patient data leaves the UK). One setting, ZOIKO_DATA_COUNTRIES, read
here; every place a country or a destination is chosen asks `allowed`."""
from __future__ import annotations

from django.conf import settings

ANY = "*"


def countries() -> frozenset[str]:
    raw = str(getattr(settings, "ZOIKO_DATA_COUNTRIES", "GB") or "GB")
    return frozenset(c.strip().upper() for c in raw.split(",") if c.strip())


def allowed(country: str) -> bool:
    """May patient data be held in, or sent to, this country (an ISO code)?"""
    found = countries()
    return ANY in found or (country or "").upper() in found
