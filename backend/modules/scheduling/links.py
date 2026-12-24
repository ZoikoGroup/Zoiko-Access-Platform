"""Appointment links (DEV-898): the link in a reminder or confirmation that opens that one
appointment after the patient signs in.

GHE-16: a link carries no health detail and no bearer secret; it is opaque, short-lived and scoped.
The token names a booking (a random id, nothing about the care), says until when it works, and is
sealed with a key kept outside the database, so nobody can make one for another booking. It grants
nothing on its own: opening it needs a signed-in patient or guardian who may already see that
booking (checked by the API layer), so a forwarded link shows a stranger only the sign-in page.
"""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import re

from foundation.crypto import seal_short, seal_short_ok
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now

LINK_LIFE = dt.timedelta(days=14)
_PURPOSE = "appointment-link-v1"
# body (27) + key id + seal (24 hex), with no dots: a dot would make web servers treat the address
# as a file rather than a page of the app.
_SHAPE = re.compile(r"^([A-Za-z0-9_-]{27})([A-Za-z0-9]{1,16}?)([0-9a-f]{24})$")


class LinkExpired(ZoikoError):
    """A real link that is too old: the API answers so the app can say so plainly."""

    def __init__(self) -> None:
        super().__init__(ErrorCode.NOT_FOUND, fields=["expired"])


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _ref_bytes(booking_ref: str) -> bytes:
    """A public id is 16 random bytes written as 22 URL-safe characters (foundation.ids)."""
    try:
        raw = base64.urlsafe_b64decode(str(booking_ref) + "==")
    except (binascii.Error, ValueError):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["booking"]) from None
    if len(raw) != 16 or _b64(raw) != booking_ref:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["booking"])
    return raw


def appointment_link_token(booking_ref: str, *, clock: Clock | None = None) -> str:
    """The opaque token for one booking, good for LINK_LIFE from now."""
    ref = _ref_bytes(booking_ref)
    until = int((utc_now(clock) + LINK_LIFE).timestamp())
    body = _b64(ref + until.to_bytes(4, "big"))
    key_id, _, digest = seal_short(_PURPOSE, body).partition(":")
    return f"{body}{key_id}{digest}"


def open_appointment_link(token: str, *, clock: Clock | None = None) -> str:
    """The booking a token names. NOT_FOUND for anything malformed or forged (no detail given);
    LinkExpired for a genuine token past its time."""
    found = _SHAPE.match(token or "")
    if not found:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    body, key_id, digest = found.groups()
    if not seal_short_ok(f"{key_id}:{digest}", _PURPOSE, body):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    try:
        raw = base64.urlsafe_b64decode(body + "=")
    except (binascii.Error, ValueError):
        raise ZoikoError(ErrorCode.NOT_FOUND) from None
    if len(raw) != 20:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    until = int.from_bytes(raw[16:], "big")
    if utc_now(clock).timestamp() > until:
        raise LinkExpired()
    return _b64(raw[:16])
