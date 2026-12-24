"""Front-desk check-in codes (DEV-901): the QR on the reception screen.

The code names one place (a clinic location) and one day in that place's own time zone, sealed with
a key kept outside the database. It holds nothing about any patient and grants nothing by itself:
scanning it opens the patient app, which still needs the patient to be signed in, and only then
checks in their own confirmed appointment at that place near its time. Because it changes every day,
a photo of yesterday's screen does not work today.
"""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import re
from zoneinfo import ZoneInfo

from foundation.crypto import seal_short, seal_short_ok
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now

_PURPOSE = "desk-checkin-v1"
_EPOCH = dt.date(2020, 1, 1)
# place (16 bytes) + day (2 bytes) = 24 characters, then key id and a 24-hex seal; no dots.
_SHAPE = re.compile(r"^([A-Za-z0-9_-]{24})([A-Za-z0-9]{1,16}?)([0-9a-f]{24})$")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _place_bytes(location_ref: str) -> bytes:
    try:
        raw = base64.urlsafe_b64decode(str(location_ref) + "==")
    except (binascii.Error, ValueError):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["location"]) from None
    if len(raw) != 16 or _b64(raw) != location_ref:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["location"])
    return raw


def local_day(time_zone: str, *, clock: Clock | None = None) -> dt.date:
    return utc_now(clock).astimezone(ZoneInfo(time_zone)).date()


def desk_code(location_ref: str, time_zone: str, *, clock: Clock | None = None) -> str:
    """Today's code for this place, in the place's own time zone."""
    day = (local_day(time_zone, clock=clock) - _EPOCH).days
    body = _b64(_place_bytes(location_ref) + day.to_bytes(2, "big"))
    key_id, _, digest = seal_short(_PURPOSE, body).partition(":")
    return f"{body}{key_id}{digest}"


def read_desk_code(code: str) -> tuple[str, dt.date]:
    """(place, day) a genuine code names. NOT_FOUND for anything malformed or forged. Whether the
    day is today where that place is, the caller checks with the place's time zone."""
    found = _SHAPE.match(code or "")
    if not found:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    body, key_id, digest = found.groups()
    if not seal_short_ok(f"{key_id}:{digest}", _PURPOSE, body):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    raw = base64.urlsafe_b64decode(body)
    return _b64(raw[:16]), _EPOCH + dt.timedelta(days=int.from_bytes(raw[16:], "big"))
