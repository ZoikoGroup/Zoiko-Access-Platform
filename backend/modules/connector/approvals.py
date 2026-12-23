"""Signed approvals for a partner's certification (GHE-13 T-47, DEV-744).

Each step that moves a partner's interface forward (enrolled, certified, put live) is signed with
the platform's Ed25519 key: the signature covers the certification's identity, what it is
certified for (countries, use cases, contract), the step and who took it. A row an administrator
edited in the database (a stage changed to "live", a wider scope, another approver) fails the
check and the partner counts as not live, the same way a changed country pack does.

TEMPORARY (decision 4, keys): the key is the same one that signs country packs
(`ZOIKO_PACK_SIGNING_KEY`), with its own derivation label when none is set. Who holds the real key,
and a separate approvers' key per person, is open.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.conf import settings

from foundation.timeutil import utc_now

from .models import ConnectorCertification

STEPS = ("enrolled", "certified", "live")
_LABEL = b"zoiko-connector-approval-dev-v1:"


def _private_key() -> Ed25519PrivateKey:
    configured = (getattr(settings, "PACK_SIGNING_KEY", "") or "").strip()
    if configured:
        seed = base64.b64decode(configured, validate=True)
        if len(seed) != 32:
            raise ValueError("ZOIKO_PACK_SIGNING_KEY must be 32 bytes of base64")
    else:
        seed = hashlib.sha256(_LABEL + settings.SECRET_KEY.encode()).digest()
    return Ed25519PrivateKey.from_private_bytes(seed)


def key_id() -> str:
    public = _private_key().public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return hashlib.sha256(public).hexdigest()[:16]


def _body(row: ConnectorCertification, step: str, actor: str, kid: str) -> bytes:
    body: dict[str, Any] = {
        "cert": row.public_id, "connector": row.connector_key, "version": row.profile_version,
        "auth": row.auth_scheme, "step": step, "actor": actor, "key_id": kid,
        "tenant_id": str(row.tenant_id), "cell_id": row.cell_id,
    }
    if step != "enrolled":       # the scope is set after enrolling; certifying signs what it covers
        body.update(regions=sorted(row.regions or []), use_cases=sorted(row.use_cases or []),
                    contract=row.contract_ref)
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def add(row: ConnectorCertification, step: str, actor: str, clock: Any = None) -> None:
    """Sign this step as it is now. The caller saves the row (field `approvals`)."""
    kid = key_id()
    signature = base64.b64encode(_private_key().sign(_body(row, step, actor, kid))).decode()
    row.approvals = [a for a in (row.approvals or []) if a.get("step") != step] + [{
        "step": step, "actor": actor, "at": utc_now(clock).isoformat(), "key_id": kid,
        "signature": signature}]


def _good(row: ConnectorCertification, approval: dict[str, Any]) -> bool:
    try:
        if approval.get("key_id") != key_id():
            return False
        raw = base64.b64decode(approval.get("signature", ""), validate=True)
        _private_key().public_key().verify(
            raw, _body(row, approval["step"], approval["actor"], approval["key_id"]))
    except (binascii.Error, InvalidSignature, ValueError, KeyError, TypeError):
        return False
    return True


def verified(row: ConnectorCertification) -> bool:
    """Every step this stage needs is signed, the signature is good for the row as it is now, and
    the people who signed are the ones the row names (and, for the three steps, three people)."""
    by_step = {a.get("step"): a for a in (row.approvals or []) if isinstance(a, dict)}
    named = {"enrolled": row.enrolled_by_ref, "certified": row.certified_by_ref,
             "live": row.live_by_ref}
    needed = [s for s in STEPS if named[s]]
    if "enrolled" not in needed or not needed:
        return False
    for step in needed:
        a = by_step.get(step)
        if a is None or a.get("actor") != named[step] or not _good(row, a):
            return False
    return True


def summary(row: ConnectorCertification) -> list[dict[str, Any]]:
    """What the screen shows: each step, who, when, and whether the signature holds."""
    return [{"step": a.get("step"), "actor": a.get("actor"), "at": a.get("at"),
             "valid": _good(row, a)} for a in (row.approvals or []) if isinstance(a, dict)]
