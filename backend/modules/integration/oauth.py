"""Interactive authorization for partner apps (GHE-13 T-09, DEV-765).

Until now a partner used a long-lived key. A partner APP can instead send a person who manages
partners to Zoiko to agree, and then act with a short-lived token for only what they agreed:

1. The partner app is registered like any partner (an active key), and a managing person records
   the EXACT addresses it may be sent back to (`redirect_uris`: https, no wildcard, no fragment).
2. The partner app sends the browser to the operations app with a PKCE challenge (S256 only: no
   "plain") and a state value. The managing person sees the app and the scopes and approves; the
   answer is the redirect address with a single-use CODE (60 seconds) and the state.
3. The app swaps the code and its PKCE verifier for an ACCESS TOKEN (one hour). The redirect
   address must be the same one as at step 2. A code used twice ends the token it made.
4. The token works on the public API like a key, for the agreed scopes only (never more than the
   key itself holds). It stops when the key is suspended or revoked.

The code and token are kept only as hashes; every failure to swap answers the same 401."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import re
import secrets
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

from django.conf import settings
from django.db import transaction

from foundation.cell_context import CellContext, require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy
from modules.trust import api as trust

from .inbound import MANAGING_ROLES, _scope, scopes_of
from .models import ClientState, OAuthGrant, PartnerClient

WRITE = "write:integration"
CODE_SECONDS = 60
TOKEN_SECONDS = 3600
MAX_REDIRECTS = 5
_CODE = re.compile(r"^zac\.([A-Za-z0-9_-]{8,40})\.([A-Za-z0-9_-]{32,64})$")
TOKEN = re.compile(r"^zat\.([A-Za-z0-9_-]{8,40})\.([A-Za-z0-9_-]{32,64})$")
_CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")                 # base64url of a SHA-256
_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")             # RFC 7636
_LOCAL = ("localhost", "127.0.0.1")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _bad() -> ZoikoError:
    return ZoikoError(ErrorCode.UNAUTHENTICATED, fields=["grant"])    # one answer for every failure


def clean_redirects(value: Any) -> list[str]:
    """Exact https addresses (http only for localhost on a development server)."""
    if not isinstance(value, list) or len(value) > MAX_REDIRECTS:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["redirect_uris"])
    out: list[str] = []
    for item in value:
        uri = item.strip() if isinstance(item, str) else ""
        parts = urlsplit(uri)
        local = parts.hostname in _LOCAL and getattr(settings, "DEBUG", False)
        scheme_ok = parts.scheme == "https" or (parts.scheme == "http" and local)
        ok = (len(uri) <= 300 and parts.hostname and not parts.fragment and not parts.username
              and "*" not in uri and scheme_ok)
        if not ok:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["redirect_uris"])
        out.append(urlunsplit(parts))
    return sorted(set(out))


def set_redirects(*, client_ref: str, uris: Any, actor_public_id: str,
                  decision: policy.Decision, organization_ref: str | None) -> dict[str, Any]:
    """A managing person records where a partner app may be sent back to (replaces the list)."""
    policy.check_receipt(decision, actor_public_id=actor_public_id, operation=WRITE,
                         organization_public_id=organization_ref)
    if decision.role_code not in MANAGING_ROLES:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    clean = clean_redirects(uris)
    with transaction.atomic():
        row = PartnerClient.objects.select_for_update().filter(
            public_id=client_ref, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.state == ClientState.REVOKED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.redirect_uris = clean
        row.entity_version += 1
        row.save(update_fields=["redirect_uris", "entity_version", "updated_at"])
        record(actor_ref=actor_public_id, action="integration.oauth_redirects",
               object_type="partner_client", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED, reason_code=f"{len(clean)}_addresses")
        return {"public_id": row.public_id, "redirect_uris": clean}


def describe(*, key_id: Any, scope: Any = None) -> dict[str, Any]:
    """What the consent screen shows: the app and the scopes it asks for. Nothing is granted."""
    row = _active_client(key_id)
    return {"label": row.label, "environment": row.environment,
            "scopes": _ask(row, scope), "redirect_uris": list(row.redirect_uris or [])}


def _active_client(key_id: Any) -> PartnerClient:
    row = (PartnerClient.objects.filter(key_id=key_id, state=ClientState.ACTIVE, **_scope()).first()
           if isinstance(key_id, str) else None)
    if row is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["client_id"])
    return row


def _ask(client: PartnerClient, scope: Any) -> list[str]:
    allowed = scopes_of(client)
    if scope in (None, ""):
        return allowed
    wanted = scope.split() if isinstance(scope, str) else None
    if not wanted or any(s not in allowed for s in wanted):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["scope"])
    return sorted(set(wanted))


def approve(*, key_id: Any, redirect_uri: Any, code_challenge: Any, code_challenge_method: Any,
            scope: Any, state: Any, actor_public_id: str, decision: policy.Decision,
            organization_ref: str | None, clock: Clock | None = None) -> dict[str, Any]:
    """The managing person agrees. Returns the address to send the browser to: the registered
    redirect address plus the single-use code and the app's own state value."""
    policy.check_receipt(decision, actor_public_id=actor_public_id, operation=WRITE,
                         organization_public_id=organization_ref)
    if decision.role_code not in MANAGING_ROLES:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if code_challenge_method != "S256":
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["code_challenge_method"])
    if not isinstance(code_challenge, str) or not _CHALLENGE.match(code_challenge):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["code_challenge"])
    if state is not None and (not isinstance(state, str) or len(state) > 200):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["state"])
    now = utc_now(clock)
    ctx = require_context()
    with transaction.atomic():
        client = _active_client(key_id)
        if redirect_uri not in (client.redirect_uris or []):       # exact match, never a prefix
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["redirect_uri"])
        granted = _ask(client, scope)
        code = f"zac.{trust.tenant_public_id(ctx.tenant_id)}.{secrets.token_urlsafe(32)}"
        OAuthGrant.objects.create(
            client=client, code_hash=_digest(code), redirect_uri=str(redirect_uri),
            code_challenge=code_challenge, scopes=granted, approved_by_ref=actor_public_id,
            code_expires_at=now + dt.timedelta(seconds=CODE_SECONDS),
            **_scope())
        record(actor_ref=actor_public_id, action="integration.oauth_approved",
               object_type="partner_client", object_ref=client.public_id,
               outcome=AuditOutcome.ALLOWED, reason_code="+".join(granted))
    sep = "&" if "?" in str(redirect_uri) else "?"
    query = f"code={code}" + (f"&state={quote(state, safe='')}" if state else "")
    return {"redirect_to": f"{redirect_uri}{sep}{query}", "scopes": granted}


def exchange(*, code: Any, code_verifier: Any, redirect_uri: Any, client_id: Any,
             clock: Clock | None = None) -> dict[str, Any]:
    """The app swaps the code for an access token. Every failure is the same 401."""
    found = _CODE.match(code) if isinstance(code, str) else None
    if (not found or not isinstance(code_verifier, str) or not _VERIFIER.match(code_verifier)
            or not isinstance(redirect_uri, str) or not isinstance(client_id, str)):
        raise _bad()
    try:
        ctx = trust.context_for(found.group(1))
    except ZoikoError:
        raise _bad() from None
    now = utc_now(clock)
    token = ""
    granted: list[str] = []
    with tenant_transaction(ctx), transaction.atomic():
        grant = (OAuthGrant.objects.select_for_update().select_related("client")
                 .filter(code_hash=_digest(code), cell_id=ctx.cell_id,
                         tenant_id=ctx.tenant_id).first())
        if grant is not None:
            if grant.code_used_at is not None:
                # A code used twice: whoever holds the token it made must not keep it (RFC 6749).
                OAuthGrant.objects.filter(pk=grant.pk, revoked_at__isnull=True).update(
                    revoked_at=now)
                record(actor_ref=grant.client.public_id, action="integration.oauth_code_reused",
                       object_type="partner_client", object_ref=grant.client.public_id,
                       outcome=AuditOutcome.DENIED)
            else:
                wanted = base64.urlsafe_b64encode(
                    hashlib.sha256(code_verifier.encode()).digest()).rstrip(b"=").decode()
                ok = (grant.code_expires_at > now and grant.client.key_id == client_id
                      and grant.client.state == ClientState.ACTIVE
                      and grant.redirect_uri == redirect_uri
                      and hmac.compare_digest(wanted.encode(), grant.code_challenge.encode()))
                grant.code_used_at = now                      # spent whether it worked or not
                if ok:
                    token = f"zat.{found.group(1)}.{secrets.token_urlsafe(32)}"
                    grant.token_hash = _digest(token)
                    grant.token_expires_at = now + dt.timedelta(seconds=TOKEN_SECONDS)
                    granted = list(grant.scopes)
                    record(actor_ref=grant.client.public_id,
                           action="integration.oauth_token_issued", object_type="partner_client",
                           object_ref=grant.client.public_id, outcome=AuditOutcome.ALLOWED,
                           reason_code="+".join(granted))
                grant.save(update_fields=["code_used_at", "token_hash", "token_expires_at",
                                          "updated_at"])
    if not token:                                  # raised after the transaction, so it is kept
        raise _bad()
    return {"access_token": token, "token_type": "Bearer", "expires_in": TOKEN_SECONDS,
            "scope": " ".join(granted)}


def caller_for_token(token: str, clock: Clock | None = None) -> tuple[CellContext, PartnerClient,
                                                                      list[str]] | None:
    """For the public API: the customer, the key and the agreed scopes behind a live token, or
    None. Runs in its own tenant transaction; the caller binds the context after."""
    found = TOKEN.match(token)
    if not found:
        return None
    try:
        ctx = trust.context_for(found.group(1))
    except ZoikoError:
        return None
    now = utc_now(clock)
    with tenant_transaction(ctx):
        grant = (OAuthGrant.objects.select_related("client")
                 .filter(token_hash=_digest(token), cell_id=ctx.cell_id,
                         tenant_id=ctx.tenant_id, revoked_at__isnull=True).first())
        if (grant is None or grant.token_expires_at is None or grant.token_expires_at <= now
                or grant.client.state != ClientState.ACTIVE):
            return None
        allowed = set(scopes_of(grant.client))              # never more than the key itself holds
        return ctx, grant.client, sorted(s for s in grant.scopes if s in allowed)
