"""Calling Google Cloud without an SDK (decided 23 Dec 2026, DEV-894: Google Cloud in London, with
Cloud KMS for the master key): plain HTTPS, standard library only, like foundation/aws.py.

Credentials: on Cloud Run the service's own identity, from the metadata server (an access token that
lasts about an hour, refreshed before it ends), so no long-lived key is ever stored. Outside Google
Cloud, GCP_ACCESS_TOKEN may give a short-lived token for a one-off run (never in a file).

Nothing here logs a token, a request body or an answer; an error says only which service failed and
the HTTP status, never the key's name or the text Google sent back.
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from django.conf import settings

TIMEOUT_SECONDS = 5.0
METADATA_IDENTITY_URL = ("http://metadata.google.internal/computeMetadata/v1/instance/"
                         "service-accounts/default/token")
KMS_HOST = "https://cloudkms.googleapis.com/v1/"
# projects/<p>/locations/<l>/keyRings/<r>/cryptoKeys/<k>: what ZOIKO_GCP_KMS_KEY must look like.
KEY_NAME = re.compile(
    r"^projects/[a-z][a-z0-9-]{4,28}[a-z0-9]/locations/[a-z0-9-]{2,40}/"
    r"keyRings/[A-Za-z0-9_-]{1,63}/cryptoKeys/[A-Za-z0-9_-]{1,63}$")
EARLY_REFRESH_SECONDS = 60


class GcpError(Exception):
    """A Google Cloud call failed. The message names the service and status only."""


_lock = threading.Lock()
_token: dict[str, Any] = {"value": "", "until": 0.0}


def _read(request: urllib.request.Request, service: str) -> bytes:
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as answer:  # noqa: S310
            return bytes(answer.read())
    except urllib.error.HTTPError as exc:
        raise GcpError(f"{service} answered {exc.code}") from None
    except TimeoutError:
        raise GcpError(f"{service} timed out") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise GcpError(f"{service} timed out") from None
        raise GcpError(f"{service} could not be reached") from None
    except OSError:
        raise GcpError(f"{service} could not be reached") from None


def access_token(now: float | None = None) -> str:
    """A bearer token for the service's own identity, kept until shortly before it ends."""
    given = os.environ.get("GCP_ACCESS_TOKEN", "").strip()
    if given:
        return given
    moment = time.time() if now is None else now
    with _lock:
        if _token["value"] and moment < _token["until"]:
            return str(_token["value"])
        request = urllib.request.Request(  # noqa: S310 - a fixed http address inside Google Cloud
            METADATA_IDENTITY_URL, headers={"Metadata-Flavor": "Google"})
        raw = _read(request, "metadata")
        try:
            found = json.loads(raw)
            value = str(found["access_token"])
            lasts = float(found.get("expires_in", 0))
        except (ValueError, KeyError, TypeError):
            raise GcpError("metadata gave an unreadable answer") from None
        if not value:
            raise GcpError("metadata gave an unreadable answer")
        _token["value"] = value
        _token["until"] = moment + max(0.0, lasts - EARLY_REFRESH_SECONDS)
        return value


def forget_token() -> None:
    """Drop the kept token (tests, and after Google refuses it)."""
    with _lock:
        _token["value"], _token["until"] = "", 0.0


def kms_key_name() -> str:
    name = str(getattr(settings, "GCP_KMS_KEY", "") or "").strip()
    if not KEY_NAME.match(name):
        raise GcpError("kms key name is not set or not valid (ZOIKO_GCP_KMS_KEY)")
    return name


def kms_decrypt(blob_b64: str) -> bytes:
    """Unwrap a data key Cloud KMS encrypted (its ciphertext, base64). The plain key stays in this
    process's memory only."""
    body = json.dumps({"ciphertext": blob_b64}).encode()
    request = urllib.request.Request(  # noqa: S310 - https to Google's fixed KMS address
        f"{KMS_HOST}{kms_key_name()}:decrypt", data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {access_token()}"})
    try:
        raw = _read(request, "kms")
    except GcpError as exc:
        if str(exc) == "kms answered 401":
            forget_token()                 # an expired or revoked token: fetch a new one next time
        raise
    try:
        return base64.b64decode(str(json.loads(raw)["plaintext"]), validate=True)
    except (ValueError, KeyError, TypeError):
        raise GcpError("kms gave an unreadable answer") from None
