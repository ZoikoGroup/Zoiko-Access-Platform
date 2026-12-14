"""The id that ties one request to its logs, audit rows and error responses."""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import uuid
from contextvars import ContextVar, Token

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

# A client may send its own id so it can correlate calls. We accept only a safe shape,
# so a malicious value can never reach logs or headers.
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def new_request_id() -> str:
    return uuid.uuid4().hex


def accept_or_new(incoming: str | None) -> str:
    if incoming and _SAFE_ID.match(incoming):
        return incoming
    return new_request_id()


def set_request_id(value: str) -> Token[str | None]:
    return _request_id.set(value)


def reset_request_id(token: Token[str | None]) -> None:
    _request_id.reset(token)


def get_request_id() -> str:
    return _request_id.get() or "-"


# The reason a person says they are acting (GHE-06 "why": purpose_code). It is only a CLAIM: the
# policy engine still refuses it unless the roles that person holds may act under it.
_stated_purpose: ContextVar[str | None] = ContextVar("stated_purpose", default=None)
_SAFE_PURPOSE = re.compile(r"^[A-Z_]{3,32}$")


def set_stated_purpose(incoming: str | None) -> Token[str | None]:
    return _stated_purpose.set(incoming if incoming and _SAFE_PURPOSE.match(incoming) else None)


def reset_stated_purpose(token: Token[str | None]) -> None:
    _stated_purpose.reset(token)


def get_stated_purpose() -> str | None:
    return _stated_purpose.get()


# Facts about the signed-in person that the audit record keeps (GHE-10 audit_event): set by the
# endpoint wrapper once the person is known, read when an event is written. Never a token.
_audit_extra: ContextVar[dict[str, str] | None] = ContextVar("audit_extra", default=None)


def set_audit_extra(values: dict[str, str]) -> Token[dict[str, str] | None]:
    return _audit_extra.set(values)


def reset_audit_extra(token: Token[dict[str, str] | None]) -> None:
    _audit_extra.reset(token)


def get_audit_extra() -> dict[str, str]:
    return _audit_extra.get() or {}


# A short label for the device a request came from ("Chrome on Windows"), for the list of a
# person's sign-ins (DEV-440). Only the browser family and the system are kept, never the full
# User-Agent string, which can single a person out.
_device: ContextVar[str] = ContextVar("device", default="")
_BROWSERS = (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
             ("Safari/", "Safari"))
_SYSTEMS = (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"),
            ("iPad", "iPad"), ("Mac OS X", "Mac"), ("CrOS", "ChromeOS"), ("Linux", "Linux"))


def device_label(user_agent: str | None) -> str:
    ua = user_agent or ""
    browser = next((name for mark, name in _BROWSERS if mark in ua), "")
    system = next((name for mark, name in _SYSTEMS if mark in ua), "")
    if browser and system:
        return f"{browser} on {system}"
    return browser or system or ("App or script" if ua else "")


def set_device(user_agent: str | None) -> Token[str]:
    return _device.set(device_label(user_agent))


def reset_device(token: Token[str]) -> None:
    _device.reset(token)


def get_device() -> str:
    return _device.get()


# The sign-in session the current request belongs to (its public id, from the signed token), so a
# token issued again during the request (a new password, two-step switched on) stays the same
# session. Set by the endpoint wrapper, always reset after the request.
_sign_in_session: ContextVar[str] = ContextVar("sign_in_session", default="")


def set_sign_in_session(value: str) -> Token[str]:
    return _sign_in_session.set(value)


def reset_sign_in_session(token: Token[str]) -> None:
    _sign_in_session.reset(token)


def get_sign_in_session() -> str:
    return _sign_in_session.get()


# Whose account a family member is acting in right now (URL architecture /portal/caregiver,
# "caregiver context selection"; DEV-443): the public id of one person, from the
# X-Zoiko-Acting-For header. It only ever NARROWS what a login may reach (trust.reachable_persons
# keeps it only if the login may already act for that person); it never grants anything.
_acting_for: ContextVar[str] = ContextVar("acting_for", default="")
_SAFE_PERSON = re.compile(r"^[A-Za-z0-9_-]{8,22}$")


def set_acting_for(incoming: str | None) -> Token[str]:
    return _acting_for.set(incoming if incoming and _SAFE_PERSON.match(incoming) else "")


def reset_acting_for(token: Token[str]) -> None:
    _acting_for.reset(token)


def get_acting_for() -> str:
    return _acting_for.get()


META_KEY = "ZOIKO_REQUEST_ID"


class RequestIdFilter(logging.Filter):
    """Adds `request_id` to every log record so log lines can be matched to a request.

    Django writes some log lines (e.g. "Internal Server Error") AFTER our middleware has
    finished, when the context variable is already cleared. Those records carry the request
    object, so we fall back to the id stored on it.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        request_id = get_request_id()
        if request_id == "-":
            request = getattr(record, "request", None)
            meta = getattr(request, "META", None)
            if isinstance(meta, dict):
                request_id = str(meta.get(META_KEY, "-"))
        record.request_id = request_id
        return True


# Where the current call came from, for the audit record (API trace T-49; DEV-506): which door of
# the API ("staff", "auth", "partners"...) and a masked network fingerprint, never the address
# itself. The fingerprint is keyed, so the address cannot be recovered by trying every address;
# the same address gives the same fingerprint, so a reader can still see calls came from one place.
# Outside a request (a scheduled job, the worker) it stays "system".
_origin: ContextVar[str] = ContextVar("origin", default="system")
_DOOR = re.compile(r"^/api/v1/([a-z][a-z0-9_-]{0,15})")


def origin_label(path: str, address: str, key: str) -> str:
    match = _DOOR.match(path or "")
    door = match.group(1) if match else "web"
    net = hmac.new(key.encode(), (address or "unknown").encode(), hashlib.sha256).hexdigest()[:12]
    return f"{door}:{net}"


def set_origin(value: str) -> Token[str]:
    return _origin.set(value[:32])


def reset_origin(token: Token[str]) -> None:
    _origin.reset(token)


def get_origin() -> str:
    return _origin.get()
