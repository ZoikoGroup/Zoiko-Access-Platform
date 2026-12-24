"""Sign in with a one-time code (DEV-896): a patient or guardian types only their email address or
phone number, gets a six-digit code, and types it back. No clinic name, no password.

Rules
- Patients and guardians only (R01, R02). Staff, doctors, partners and Zoiko's own staff keep their
  password (and two-step) sign-in.
- A code goes only where the person has PROVED it is theirs: a verified login email, or a phone
  number checked with a code before (DEV-198). Never to a number a clinic typed in.
- Asking for a code always gets the same answer, whether or not anyone has that address or number,
  so the page never tells who is a patient anywhere.
- A code lasts 10 minutes and allows 5 tries; at most 3 codes are sent to an account in 15
  minutes. Only a keyed fingerprint of the code is stored (in AuthToken, purpose sign_in_code).
- One address or number can belong to more than one account: a patient registered at two clinics,
  or a family sharing one phone. Which accounts there are is shown only AFTER the right code was
  typed, as a short-lived choice; a person who does not hold the phone learns nothing.
- A person with an authenticator app still enters its code afterwards (DEV-380), as with a password.
- GHE-16: the code says nothing about health and is not a link; GHE-15 §8: an accessible sign-in
  that asks nothing to be remembered.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass

from django.conf import settings

from foundation.cell_context import build_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.mail import mask_address, queue_email
from foundation.texts import queue_text
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .auth import (
    SIGN_IN_WHILE_SUSPENDED,
    LoginResult,
    login_of_deceased,
    second_step_for,
    session_for,
)
from .models import (
    ActorType,
    AuthToken,
    Credential,
    Status,
    Tenant,
    TenantType,
    TokenPurpose,
)
from .people import preferred_language

CODE_LIFE = dt.timedelta(minutes=10)
MAX_TRIES = 5
SEND_WINDOW = dt.timedelta(minutes=15)
MAX_SENDS = 3
CHOICE_LIFE = dt.timedelta(minutes=5)
CHOICE_PREFIX = "zc1"
CODE_PEOPLE = (ActorType.PATIENT, ActorType.PROXY)

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
_PHONE = re.compile(r"^\+[1-9][0-9]{7,14}$")            # international (E.164), as texts need

# Finds, inside the bound tenant, the logins (actor public ids) that have PROVED this phone number.
# Given by the API layer (comms owns phone checks; modules do not import each other).
PhoneOwners = Callable[[str], list[str]]


@dataclass(frozen=True)
class Contact:
    kind: str           # "email" or "phone"
    value: str


def parse_contact(raw: object) -> Contact:
    """An email address, or a phone number with its country code (+91 98..., 0091 98...)."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 254:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["contact"])
    text = raw.strip()
    if "@" in text:
        if not _EMAIL.match(text):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["contact"])
        return Contact("email", text.lower())
    number = re.sub(r"[\s().-]", "", text)
    if number.startswith("00"):
        number = "+" + number[2:]
    if not _PHONE.match(number):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["contact"])
    return Contact("phone", number)


@dataclass(frozen=True)
class Choice:
    ticket: str
    clinic: str
    login: str          # masked, so a shared phone's accounts can be told apart


@dataclass(frozen=True)
class CodeResult:
    login: LoginResult | None = None
    choices: tuple[Choice, ...] = ()


# ------------------------------------------------------------------ fingerprints and tickets
def _key(label: bytes) -> bytes:
    return hmac.new(settings.SECRET_KEY.encode(), label, hashlib.sha256).digest()


def _code_digest(actor_public_id: str, code: str) -> str:
    return hmac.new(_key(b"zoiko-sign-in-code-v1"), f"{actor_public_id}|{code}".encode(),
                    hashlib.sha256).hexdigest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _sign_choice(body: str) -> str:
    return _b64(hmac.new(_key(b"zoiko-code-choice-v1"), body.encode(), hashlib.sha256).digest())


def _choice_ticket(tenant: Tenant, cred: Credential, remember: bool, now: dt.datetime) -> str:
    payload = {"t": tenant.public_id, "a": cred.actor.public_id, "e": cred.session_epoch,
               "r": int(remember), "exp": int((now + CHOICE_LIFE).timestamp())}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    return f"{CHOICE_PREFIX}.{body}.{_sign_choice(body)}"


def _read_choice(ticket: object, now: dt.datetime) -> dict[str, object]:
    try:
        if not isinstance(ticket, str):
            raise ValueError
        prefix, body, signature = ticket.split(".")
        if prefix != CHOICE_PREFIX or not hmac.compare_digest(_sign_choice(body), signature):
            raise ValueError
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if int(data["exp"]) <= int(now.timestamp()):
            raise ValueError
        return dict(data)
    except (ValueError, KeyError, TypeError, binascii.Error):
        raise ZoikoError(ErrorCode.UNAUTHENTICATED) from None


# ------------------------------------------------------------------ who the contact belongs to
def _tenants() -> list[Tenant]:
    return list(Tenant.objects.filter(cell_id=settings.ZOIKO_CELL_ID,
                                      status__in=SIGN_IN_WHILE_SUSPENDED)
                .exclude(type=TenantType.PLATFORM).order_by("created_at"))


def _matches(tenant: Tenant, contact: Contact, phone_owners: PhoneOwners) -> list[Credential]:
    """The usable patient and guardian logins in the bound tenant that proved this contact."""
    rows = Credential.objects.select_related("actor").filter(
        cell_id=tenant.cell_id, tenant_id=tenant.id,             # explicit, as well as RLS
        signup_pending=False, actor__status=Status.ACTIVE,
        actor__actor_type__in=CODE_PEOPLE if tenant.status == Status.ACTIVE
        else (ActorType.PATIENT,))          # a suspended customer: only patients' own rights
    if contact.kind == "email":
        rows = rows.filter(email__iexact=contact.value, email_verified_at__isnull=False)
    else:
        owners = phone_owners(contact.value)
        if not owners:
            return []
        rows = rows.filter(actor__public_id__in=owners)
    return [c for c in rows.order_by("created_at") if not login_of_deceased(c.actor)]


def _audit(actor: str, action: str, outcome: AuditOutcome, reason: str = "") -> None:
    record(actor_ref=actor, action=action, object_type="actor", object_ref=actor,
           outcome=outcome, reason_code=reason)


# ------------------------------------------------------------------ the three steps
def request_code(contact_raw: object, *, phone_owners: PhoneOwners,
                 clock: Clock | None = None) -> None:
    """Send one code to the contact if any usable account proved it. Always returns normally."""
    now = utc_now(clock)
    contact = parse_contact(contact_raw)
    code = f"{secrets.randbelow(1_000_000):06d}"
    sent = False
    for tenant in _tenants():
        with tenant_transaction(build_context(tenant.id)):
            for cred in _matches(tenant, contact, phone_owners):
                recent = AuthToken.objects.filter(
                    actor=cred.actor, purpose=TokenPurpose.SIGN_IN_CODE,
                    created_at__gte=now - SEND_WINDOW).count()
                if recent >= MAX_SENDS:
                    _audit(cred.actor.public_id, "auth.code_sent", AuditOutcome.DENIED, "too_many")
                    continue
                AuthToken.objects.filter(actor=cred.actor, purpose=TokenPurpose.SIGN_IN_CODE,
                                         used_at__isnull=True).update(used_at=now)
                AuthToken.objects.create(
                    actor=cred.actor, purpose=TokenPurpose.SIGN_IN_CODE,
                    token_hash=_code_digest(cred.actor.public_id, code), expires_at=now + CODE_LIFE)
                _audit(cred.actor.public_id, "auth.code_sent", AuditOutcome.ALLOWED, contact.kind)
                if not sent:          # one message, whatever the number of accounts
                    language = preferred_language(actor=cred.actor)
                    if contact.kind == "email":
                        queue_email(kind="sign_in_code", to_address=cred.email,
                                    values={"code": code}, language=language)
                    else:
                        queue_text(kind="sign_in_code", to_number=contact.value, template="code",
                                   values={"code": code}, language=language)
                    sent = True


def verify_code(contact_raw: object, code: object, *, remember: bool,
                phone_owners: PhoneOwners, clock: Clock | None = None) -> CodeResult:
    """The right code signs in (or offers the accounts to choose from). Anything else: 401."""
    now = utc_now(clock)
    contact = parse_contact(contact_raw)
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code.strip()):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["code"])
    code = code.strip()
    found: list[tuple[Tenant, Credential]] = []
    for tenant in _tenants():
        with tenant_transaction(build_context(tenant.id)):
            for cred in _matches(tenant, contact, phone_owners):
                token = AuthToken.objects.select_for_update().filter(
                    actor=cred.actor, purpose=TokenPurpose.SIGN_IN_CODE, used_at__isnull=True,
                    expires_at__gt=now).order_by("-created_at").first()
                if token is None:
                    continue
                if hmac.compare_digest(token.token_hash, _code_digest(cred.actor.public_id, code)):
                    token.used_at = now
                    token.save(update_fields=["used_at", "updated_at"])
                    found.append((tenant, cred))
                    continue
                token.tries += 1
                if token.tries >= MAX_TRIES:
                    token.used_at = now          # used up: a new code must be asked for
                token.save(update_fields=["tries", "used_at", "updated_at"])
                _audit(cred.actor.public_id, "auth.code_wrong", AuditOutcome.DENIED)
    # Raised only now, after every tenant's transaction committed: the used-up tries are kept.
    if not found:
        raise ZoikoError(ErrorCode.UNAUTHENTICATED)
    if len(found) == 1:
        tenant, cred = found[0]
        return CodeResult(login=_sign_in(tenant.public_id, cred.actor.public_id,
                                         cred.session_epoch, remember, now))
    return CodeResult(choices=tuple(
        Choice(_choice_ticket(t, c, remember, now), t.name, mask_address(c.login)
               if "@" in c.login else c.login[:2] + "***")
        for t, c in found))


def choose_account(ticket: object, *, clock: Clock | None = None) -> LoginResult:
    """One of the accounts offered after the right code (a shared phone, or two clinics)."""
    now = utc_now(clock)
    data = _read_choice(ticket, now)
    return _sign_in(str(data["t"]), str(data["a"]), int(str(data["e"])), bool(data["r"]), now)


def _sign_in(tenant_public_id: str, actor_public_id: str, epoch: int, remember: bool,
             now: dt.datetime) -> LoginResult:
    tenant = Tenant.objects.filter(cell_id=settings.ZOIKO_CELL_ID, public_id=tenant_public_id,
                                   status__in=SIGN_IN_WHILE_SUSPENDED).first()
    if tenant is None:
        raise ZoikoError(ErrorCode.UNAUTHENTICATED)
    with tenant_transaction(build_context(tenant.id)):
        cred = Credential.objects.select_for_update().select_related("actor").filter(
            cell_id=tenant.cell_id, tenant_id=tenant.id, actor__public_id=actor_public_id,
            actor__status=Status.ACTIVE, actor__actor_type__in=CODE_PEOPLE).first()
        if cred is None or cred.session_epoch != epoch or login_of_deceased(cred.actor):
            result = None
        elif cred.totp_enabled_at is not None:
            result = second_step_for(tenant, cred, remember=remember, now=now)
        else:
            result = session_for(tenant, cred, remember=remember, now=now, reason="code")
    if result is None:
        raise ZoikoError(ErrorCode.UNAUTHENTICATED)
    return result
