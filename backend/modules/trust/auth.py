"""Password login, signed session tokens, and sign-out. A development-grade stand-in for the
real identity provider (DEV-030): the rest of the system only sees `authenticate()` results.

Safety rules in this file
- Passwords are stored only as salted scrypt hashes and compared in constant time.
- EVERY login failure (unknown organization, unknown login, wrong password, locked, suspended)
  gives the same answer, and unknown logins cost the same time as known ones.
- Five wrong passwords lock the login for 15 minutes. Failure counters are committed even
  though the request then fails.
- Tokens are HMAC-signed, expire after 8 hours, and carry a session epoch: raising the epoch
  (sign-out, password change) kills every token already issued.
- Two-step sign-in (DEV-380, two_step.py): when a login has an authenticator app, the right
  password gives only a short "second step" ticket, never a session, and does NOT reset the
  wrong-attempt counter: only the right code does, so a stolen password cannot buy endless guesses.
  A session token records when its second step was proved ("m"), for re-checks before risky acts.
- Tokens and passwords are never logged or stored in audit details.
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
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import DatabaseError, IntegrityError, transaction

from foundation.cell_context import build_context, require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.mail import queue_email
from foundation.request_context import get_device, get_sign_in_session
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .models import (
    Actor,
    ActorType,
    Credential,
    Organization,
    Person,
    SignInSession,
    Status,
    Tenant,
)
from .people import create_person, link_person_to_actor, preferred_language
from .services import active_roles, assign_role, organization_names, register_actor

if TYPE_CHECKING:
    from .dev_auth import Authenticated

TOKEN_PREFIX = "zt1"  # noqa: S105 - a label, not a secret
TOKEN_LIFETIME = dt.timedelta(hours=8)
# "Remember me": a patient only, on their own device (DEV-129; the length is a proposal).
REMEMBER_LIFETIME = dt.timedelta(days=30)
MAX_FAILURES = 5
LOCK_FOR = dt.timedelta(minutes=15)
MAX_PASSWORD = 128

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1

REGISTER_WINDOW = dt.timedelta(minutes=10)
REGISTER_MAX = 20            # new accounts per organization per window: a flood brake
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")


# ------------------------------------------------------------------ password hashing
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(stored: str, password: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = _unb64(digest)
        actual = hashlib.scrypt(
            password.encode(), salt=_unb64(salt), n=int(n), r=int(r), p=int(p),
            dklen=len(expected))
    except (ValueError, binascii.Error):
        return False
    return hmac.compare_digest(actual, expected)


# A real-looking hash to spend the same time on when the login does not exist.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def check_password_rules(password: str, login: str) -> None:
    """Minimal rules: long enough (PASSWORD_MIN_LENGTH), not the login, not one repeated char."""
    minimum = getattr(settings, "PASSWORD_MIN_LENGTH", 10)
    if not isinstance(password, str) or not minimum <= len(password) <= MAX_PASSWORD:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["password"])
    if password.lower() == login.lower() or len(set(password)) < 4:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["password"])


# ------------------------------------------------------------------ tokens
def _signing_key() -> bytes:
    secret = settings.SECRET_KEY.encode()
    return hmac.new(secret, b"zoiko-session-token-v1", hashlib.sha256).digest()


def _sign(body: str) -> str:
    return _b64(hmac.new(_signing_key(), body.encode(), hashlib.sha256).digest())


def issue_token(
    *, tenant_public_id: str, actor_public_id: str, epoch: int, now: dt.datetime,
    lifetime: dt.timedelta = TOKEN_LIFETIME, second_step_at: int = 0, session: str = "",
) -> str:
    """`second_step_at`: when this person last proved their second step (Unix seconds), or 0.
    `session`: the sign-in session (DEV-440) this token belongs to; empty for none."""
    payload = {
        "t": tenant_public_id, "a": actor_public_id, "e": epoch,
        "iat": int(now.timestamp()), "exp": int((now + lifetime).timestamp()),
        "m": int(second_step_at),
    }
    if session:
        payload["s"] = session
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    return f"{TOKEN_PREFIX}.{body}.{_sign(body)}"


@dataclass(frozen=True)
class TokenClaims:
    tenant: str
    actor: str
    epoch: int
    second_step_at: int = 0
    session: str = ""


def read_token(token: str, *, now: dt.datetime | None = None) -> TokenClaims:
    """Check the signature and expiry. Raises UNAUTHENTICATED for anything wrong."""
    try:
        prefix, body, signature = token.split(".")
        if prefix != TOKEN_PREFIX or not hmac.compare_digest(_sign(body), signature):
            raise ValueError
        data = json.loads(_unb64(body))
        if int(data["exp"]) <= int((now or utc_now()).timestamp()):
            raise ValueError
        return TokenClaims(str(data["t"]), str(data["a"]), int(data["e"]), int(data.get("m", 0)),
                           str(data.get("s", "")))
    except (ValueError, KeyError, TypeError, binascii.Error):
        raise ZoikoError(ErrorCode.UNAUTHENTICATED) from None


# ------------------------------------------------------------------ the second-step ticket
SECOND_STEP_PREFIX = "zs1"
SECOND_STEP_LIFETIME = dt.timedelta(minutes=5)


def _ticket_sign(body: str) -> str:
    key = hmac.new(settings.SECRET_KEY.encode(), b"zoiko-second-step-ticket-v1",
                   hashlib.sha256).digest()          # a different key: a ticket is never a token
    return _b64(hmac.new(key, body.encode(), hashlib.sha256).digest())


def issue_second_step_ticket(
    *, tenant_public_id: str, actor_public_id: str, epoch: int, remember: bool, now: dt.datetime,
) -> str:
    """Proof that the PASSWORD was right, good for 5 minutes and only for entering the code."""
    payload = {"t": tenant_public_id, "a": actor_public_id, "e": epoch, "r": int(remember),
               "exp": int((now + SECOND_STEP_LIFETIME).timestamp())}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    return f"{SECOND_STEP_PREFIX}.{body}.{_ticket_sign(body)}"


@dataclass(frozen=True)
class SecondStepTicket:
    tenant: str
    actor: str
    epoch: int
    remember: bool


def read_second_step_ticket(ticket: object, *, now: dt.datetime) -> SecondStepTicket:
    try:
        if not isinstance(ticket, str):
            raise ValueError
        prefix, body, signature = ticket.split(".")
        if prefix != SECOND_STEP_PREFIX or not hmac.compare_digest(_ticket_sign(body), signature):
            raise ValueError
        data = json.loads(_unb64(body))
        if int(data["exp"]) <= int(now.timestamp()):
            raise ValueError
        return SecondStepTicket(str(data["t"]), str(data["a"]), int(data["e"]), bool(data["r"]))
    except (ValueError, KeyError, TypeError, binascii.Error):
        raise ZoikoError(ErrorCode.UNAUTHENTICATED) from None


# ------------------------------------------------------------------ results
@dataclass(frozen=True)
class LoginResult:
    token: str
    expires_at: dt.datetime
    actor_public_id: str
    actor_type: str
    login: str
    tenant_public_id: str
    tenant_name: str
    tenant_type: str
    roles: list[tuple[str, str, str]]   # (role code, organization id, organization name)
    remembered: bool = False            # a 30-day session, granted only to a patient who asked
    # DEV-380. When `second_step_ticket` is set, `token` is EMPTY: the code must be entered first.
    second_step_ticket: str = ""
    # Signed in, but this customer requires two-step sign-in for staff and it is not set up yet:
    # the session can only set it up (everything else answers STEP_UP_REQUIRED).
    must_set_up_two_step: bool = False


STAFF_ONLY_PATIENT_TYPES = (ActorType.PATIENT, ActorType.PROXY)


def is_staff_login(actor_type: str) -> bool:
    """Everyone except patients and the family members acting for them."""
    return actor_type not in STAFF_ONLY_PATIENT_TYPES


def must_set_up_two_step(tenant: Tenant, actor: Actor, cred: Credential) -> bool:
    return (tenant.staff_two_step_required and is_staff_login(actor.actor_type)
            and cred.totp_enabled_at is None)


# GHE-04 AT-30 (DEV-603): suspending a customer stops new care but not people's rights over their
# data. While suspended, only these may still sign in, and the session they get is restricted: the
# views it may use are marked `while_suspended` (api/support.py), everything else is refused.
SIGN_IN_WHILE_SUSPENDED = (Status.ACTIVE, Status.SUSPENDED)


def may_use_while_suspended(actor_type: str, roles: Iterable[str]) -> bool:
    """A patient (their own requests and download) or an administrator (who answers them)."""
    return actor_type == ActorType.PATIENT or "R13" in roles


def _fail() -> ZoikoError:
    return ZoikoError(ErrorCode.UNAUTHENTICATED)


def _audit(actor: str, action: str, outcome: AuditOutcome, reason: str = "") -> None:
    record(actor_ref=actor, action=action, object_type="actor", object_ref=actor,
           outcome=outcome, reason_code=reason)


def session_for(
    tenant: Tenant, cred: Credential, *, remember: bool, now: dt.datetime,
    action: str = "auth.login", reason: str = "",
) -> LoginResult:
    """The signed session for a person who has passed every step. Call inside their tenant's
    transaction. `remember` is honoured only for a patient."""
    actor = cred.actor
    cred.last_login_at = now
    cred.save(update_fields=["last_login_at", "updated_at"])
    names = organization_names()
    roles = [(r, o, names.get(o, "")) for r, o in active_roles(actor.public_id, at=now)]
    kept = remember and actor.actor_type == ActorType.PATIENT
    lifetime = REMEMBER_LIFETIME if kept else TOKEN_LIFETIME
    token = issue_token(
        tenant_public_id=tenant.public_id, actor_public_id=actor.public_id,
        epoch=cred.session_epoch, now=now, lifetime=lifetime,
        session=start_session(cred, now, lifetime))
    _audit(actor.public_id, action, AuditOutcome.ALLOWED, reason or ("remembered" if kept else ""))
    return LoginResult(
        token, now + lifetime, actor.public_id, actor.actor_type, cred.login,
        tenant.public_id, tenant.name, tenant.type, roles, remembered=kept,
        must_set_up_two_step=must_set_up_two_step(tenant, actor, cred))


def second_step_for(tenant: Tenant, cred: Credential, *, remember: bool, now: dt.datetime
                    ) -> LoginResult:
    """The first step is done (a password, or an outside sign-in) and the two-step code is still
    owed (DEV-380): no session yet, only the ticket the code is entered with."""
    kept = remember and cred.actor.actor_type == ActorType.PATIENT
    ticket = issue_second_step_ticket(
        tenant_public_id=tenant.public_id, actor_public_id=cred.actor.public_id,
        epoch=cred.session_epoch, remember=kept, now=now)
    _audit(cred.actor.public_id, "auth.login", AuditOutcome.ALLOWED, "second_step_due")
    return LoginResult("", now + SECOND_STEP_LIFETIME, cred.actor.public_id,
                       cred.actor.actor_type, cred.login, tenant.public_id, tenant.name,
                       tenant.type, [], second_step_ticket=ticket)


# ------------------------------------------------------------------ login and sign-out
def login(
    *, tenant_name: str, login: str, password: str, remember: bool = False,
    clock: Clock | None = None,
) -> LoginResult:
    """Sign in with organization name, login and password. One answer for every failure.

    `remember` is honoured only for a patient: staff, doctors and Zoiko's own staff always get the
    short session, whatever they ask for."""
    now = utc_now(clock)
    login_id = login.strip().lower()
    tenant = (
        Tenant.objects.filter(
            cell_id=settings.ZOIKO_CELL_ID, name__iexact=tenant_name.strip(),
            status__in=SIGN_IN_WHILE_SUSPENDED)
        .first() if tenant_name.strip() else None
    )
    if tenant is None or not login_id or not isinstance(password, str) or not password:
        verify_password(_DUMMY_HASH, password if isinstance(password, str) else "")
        raise _fail()

    ctx = build_context(tenant.id)
    result: LoginResult | None = None
    sso_required = False
    with tenant_transaction(ctx):
        cred = (
            Credential.objects.select_for_update().select_related("actor")
            .filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, login=login_id).first()
        )
        if cred is None:
            verify_password(_DUMMY_HASH, password)
        else:
            locked = cred.locked_until is not None and cred.locked_until > now
            password_ok = verify_password(cred.password_hash, password)
            actor = cred.actor
            usable = (password_ok and not locked and actor.status == Status.ACTIVE
                      and not login_of_deceased(actor))
            shut_out = usable and tenant.status == Status.SUSPENDED and not (
                may_use_while_suspended(
                    actor.actor_type, [r for r, _ in active_roles(actor.public_id, at=now)]))
            usable = usable and not shut_out
            from .sso_rule import refuses_password  # noqa: PLC0415 - sso imports this module

            if usable and refuses_password(tenant, actor):
                # The customer requires outside sign-in for staff (DEV-614). Said only once the
                # password is right; the failure counter is not touched.
                sso_required = True
                _audit(actor.public_id, "auth.login", AuditOutcome.DENIED, "sso_required")
            elif usable and cred.totp_enabled_at is not None:
                # The password is right, but the code is still to come. The counter is NOT reset.
                kept = remember and actor.actor_type == ActorType.PATIENT
                ticket = issue_second_step_ticket(
                    tenant_public_id=tenant.public_id, actor_public_id=actor.public_id,
                    epoch=cred.session_epoch, remember=kept, now=now)
                _audit(actor.public_id, "auth.login", AuditOutcome.ALLOWED, "second_step_due")
                result = LoginResult(
                    "", now + SECOND_STEP_LIFETIME, actor.public_id, actor.actor_type, login_id,
                    tenant.public_id, tenant.name, tenant.type, [], second_step_ticket=ticket)
            elif shut_out:      # the password was right: nothing counts towards a lockout
                _audit(actor.public_id, "auth.login", AuditOutcome.DENIED, "tenant_suspended")
            elif usable:
                cred.failed_attempts, cred.locked_until, cred.last_login_at = 0, None, now
                cred.save(update_fields=["failed_attempts", "locked_until", "last_login_at",
                                         "updated_at"])
                names = organization_names()
                roles = [(r, o, names.get(o, "")) for r, o in active_roles(actor.public_id, at=now)]
                kept = remember and actor.actor_type == ActorType.PATIENT
                lifetime = REMEMBER_LIFETIME if kept else TOKEN_LIFETIME
                token = issue_token(
                    tenant_public_id=tenant.public_id, actor_public_id=actor.public_id,
                    epoch=cred.session_epoch, now=now, lifetime=lifetime,
                    session=start_session(cred, now, lifetime))
                _audit(actor.public_id, "auth.login", AuditOutcome.ALLOWED,
                       "remembered" if kept else "")
                result = LoginResult(
                    token, now + lifetime, actor.public_id, actor.actor_type, login_id,
                    tenant.public_id, tenant.name, tenant.type, roles, remembered=kept,
                    must_set_up_two_step=must_set_up_two_step(tenant, actor, cred))
            else:
                reason = "locked" if locked else (
                    "inactive" if password_ok else "bad_password")
                if not locked:
                    cred.failed_attempts += 1
                    if cred.failed_attempts >= MAX_FAILURES:
                        cred.locked_until, cred.failed_attempts = now + LOCK_FOR, 0
                        reason = "locked_now"
                    cred.save(update_fields=["failed_attempts", "locked_until", "updated_at"])
                _audit(actor.public_id, "auth.login", AuditOutcome.DENIED, reason)
    if sso_required:
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["sso_required"])
    if result is None:
        raise _fail()      # raised AFTER the transaction commits, so the counters are kept
    return result


_sign_in = login


def register_patient(*, tenant_name: str, login: str, clock: Clock | None = None) -> None:
    """A patient asks for their own account, if the organization allows it (GHE-06 AT-28,
    DEV-669, LEAD DECISION 16 December 2026: sign-up is finished from an email link).

    The answer is the same whether or not the address already has an account, so sign-up never
    tells anyone who is a patient here. A NEW address gets an account nobody can sign in to yet,
    and a link to choose its password: opening it proves the address is theirs. An address that
    already has an account is told someone tried; one whose sign-up was never finished gets a
    fresh link. Never takes over an account. The login must look like an email address."""
    now = utc_now(clock)
    login_id = login.strip().lower()
    if len(login_id) > 128 or not _EMAIL.match(login_id):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["login"])
    tenant = (
        Tenant.objects.filter(
            cell_id=settings.ZOIKO_CELL_ID, name__iexact=tenant_name.strip(), status=Status.ACTIVE)
        .first() if tenant_name.strip() else None
    )
    if tenant is None or not tenant.self_registration:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    ctx = build_context(tenant.id)
    with tenant_transaction(ctx):
        scope = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
        recent = Credential.objects.filter(created_at__gte=now - REGISTER_WINDOW, **scope).count()
        if recent >= REGISTER_MAX:
            raise ZoikoError(ErrorCode.RATE_LIMITED)
        orgs = Organization.objects.filter(status=Status.ACTIVE, **scope)
        org = orgs.order_by("created_at").first()
        if org is None:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        from .email_flows import send_signup_link, tell_signup_attempt  # noqa: PLC0415 - a cycle

        existing = Credential.objects.select_related("actor").filter(
            login=login_id, **scope).first()
        if existing is not None or Actor.objects.filter(
                issuer="local", subject=login_id, **scope).exists():
            # Never take over an account, and never say so on screen (AT-28). The same slow hash as
            # a new account, so the time taken does not tell the two apart either.
            hash_password(secrets.token_urlsafe(32))
            if existing is not None and existing.signup_pending:
                send_signup_link(existing, clock=clock)
            elif existing is not None:
                tell_signup_attempt(existing, tenant.name, clock=clock)
            record(actor_ref="self", action="auth.register_existing", object_type="actor",
                   object_ref=existing.actor.public_id if existing else "",
                   outcome=AuditOutcome.DENIED, reason_code="exists")
            return
        actor = register_actor(
            actor_type=ActorType.PATIENT, issuer="local", subject=login_id, by="self")
        person = create_person(by=actor.public_id)
        Person.objects.filter(pk=person.pk).update(self_registered=True)   # DEV-676
        link_person_to_actor(person.public_id, actor.public_id, by=actor.public_id)
        assign_role(
            actor_public_id=actor.public_id, organization_public_id=org.public_id,
            role_code="R01", by=actor.public_id, clock=clock)
        # A password nobody knows: the link below sets the real one.
        cred = Credential.objects.create(
            actor=actor, login=login_id, password_hash=hash_password(secrets.token_urlsafe(32)),
            email=login_id, signup_pending=True)
        record(actor_ref=actor.public_id, action="auth.register", object_type="actor",
               object_ref=actor.public_id, outcome=AuditOutcome.ALLOWED)
        send_signup_link(cred, clock=clock)


def login_of_deceased(actor: Actor) -> bool:
    """Is this login a patient's OWN login, and is that patient recorded as having died? Then it
    may not sign in or use a session (DEV-335). Withdrawing the death lets it in again. Guardians
    and staff are not affected: only the patient's own login is linked to their record."""
    return Person.objects.filter(linked_actor=actor, died_on__isnull=False).exists()


def authenticate_token(token: str, *, clock: Clock | None = None) -> Authenticated:
    """Turn a signed token into an Authenticated result, re-checking the database each time.

    GHE-05 AT-25 (DEV-454): the database is where revocation lives (the session epoch, ended
    sign-in sessions, suspended logins and tenants). When it cannot be reached, the token is
    NOT accepted on its signature alone: the request is refused as temporarily unavailable."""
    claims = read_token(token, now=utc_now(clock))
    try:
        return _checked(claims, clock)
    except DatabaseError:
        raise ZoikoError(ErrorCode.SERVICE_UNAVAILABLE) from None


def _checked(claims: TokenClaims, clock: Clock | None) -> Authenticated:
    from .dev_auth import Authenticated

    tenant = Tenant.objects.filter(
        public_id=claims.tenant, cell_id=settings.ZOIKO_CELL_ID,
        status__in=SIGN_IN_WHILE_SUSPENDED).first()
    if tenant is None:
        raise _fail()
    ctx = build_context(tenant.id)
    with tenant_transaction(ctx):
        cred = (
            Credential.objects.select_related("actor")
            .filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
                    actor__public_id=claims.actor).first()
        )
        roles = (
            tuple(r for r, _ in active_roles(cred.actor.public_id))
            if cred is not None and cred.actor.status == Status.ACTIVE else ()
        )
        deceased = cred is not None and login_of_deceased(cred.actor)
        ended = cred is not None and claims.session != "" and not _session_in_use(
            cred, claims.session, utc_now(clock))
    if (cred is None or cred.actor.status != Status.ACTIVE or cred.session_epoch != claims.epoch
            or deceased or ended):
        raise _fail()
    restricted = tenant.status == Status.SUSPENDED
    if restricted and not may_use_while_suspended(cred.actor.actor_type, roles):
        raise _fail()
    return Authenticated(
        ctx, cred.actor.public_id, cred.actor.actor_type, tenant.name, tenant.type, roles,
        second_step_at=claims.second_step_at, two_step_on=cred.totp_enabled_at is not None,
        must_set_up_two_step=must_set_up_two_step(tenant, cred.actor, cred),
        session_ref=claims.session, restricted=restricted)


# ------------------------------------------------------------------ sign-in sessions (DEV-440)
SEEN_EVERY = dt.timedelta(minutes=5)     # how often "last used" is written: not on every request


def start_session(cred: Credential, now: dt.datetime, lifetime: dt.timedelta) -> str:
    """A new sign-in on the device this request came from. Inside the person's tenant."""
    ctx = require_context()
    row = SignInSession.objects.create(
        actor=cred.actor, epoch=cred.session_epoch, device=get_device(),
        expires_at=now + lifetime, last_seen_at=now, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)
    return row.public_id


def carry_session(cred: Credential, now: dt.datetime, lifetime: dt.timedelta) -> str:
    """The session of the current request, kept when its token is issued again (a new password,
    two-step switched on or off, the second step proved again). Empty when there is none."""
    ref = get_sign_in_session()
    if not ref:
        return ""
    ctx = require_context()
    row = SignInSession.objects.filter(public_id=ref, actor=cred.actor, ended_at__isnull=True,
                                       cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    if row is None:
        return ""
    row.epoch, row.expires_at, row.last_seen_at = cred.session_epoch, now + lifetime, now
    row.save(update_fields=["epoch", "expires_at", "last_seen_at", "updated_at"])
    return ref


def _session_in_use(cred: Credential, ref: str, now: dt.datetime) -> bool:
    """Is this session still open? Notes when it was last used, at most every few minutes."""
    row = SignInSession.objects.filter(public_id=ref, actor=cred.actor, cell_id=cred.cell_id,
                                       tenant_id=cred.tenant_id).first()
    if row is None or row.ended_at is not None:
        return False
    if now - row.last_seen_at >= SEEN_EVERY:
        SignInSession.objects.filter(pk=row.pk).update(last_seen_at=now)
    return True


def list_sessions(actor_public_id: str, *, current: str = "",
                  clock: Clock | None = None) -> list[dict[str, object]]:
    """Where this person is signed in now: open, unexpired sessions of the current epoch (one
    that signing out everywhere ended is not listed), most recently used first."""
    now = utc_now(clock)
    ctx = require_context()
    cred = Credential.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
                                     actor__public_id=actor_public_id).first()
    if cred is None:
        return []
    rows = SignInSession.objects.filter(
        actor=cred.actor, epoch=cred.session_epoch, ended_at__isnull=True, expires_at__gt=now,
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).order_by("-last_seen_at")
    return [{"id": r.public_id, "device": r.device, "started_at": r.created_at.isoformat(),
             "last_seen_at": r.last_seen_at.isoformat(), "expires_at": r.expires_at.isoformat(),
             "current": r.public_id == current} for r in rows]


def end_session(actor_public_id: str, session_ref: str, *, by: str,
                clock: Clock | None = None) -> None:
    """End ONE of this person's own sessions (a lost phone, a shared computer): its token stops
    working at once; every other session goes on."""
    ctx = require_context()
    with transaction.atomic():
        row = SignInSession.objects.select_for_update().filter(
            public_id=session_ref, actor__public_id=actor_public_id, ended_at__isnull=True,
            cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        row.ended_at, row.ended_by_ref = utc_now(clock), by
        row.save(update_fields=["ended_at", "ended_by_ref", "updated_at"])
        record(actor_ref=by, action="auth.session_ended", object_type="sign_in_session",
               object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)


def revoke_sessions(actor_public_id: str, *, by: str) -> None:
    """Sign this actor out everywhere: every token already issued stops working."""
    ctx = require_context()
    with transaction.atomic():
        cred = Credential.objects.select_for_update().filter(
            cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, actor__public_id=actor_public_id
        ).first()
        if cred is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        cred.session_epoch += 1
        cred.save(update_fields=["session_epoch", "updated_at"])
        record(actor_ref=by, action="auth.sign_out", object_type="actor",
               object_ref=actor_public_id, outcome=AuditOutcome.ALLOWED)


def check_current_password(
    cred: Credential, current_password: object, now: dt.datetime, action: str
) -> bool:
    """Is this the person's current password? A wrong guess counts towards the sign-in lockout
    (5 wrong, then locked for 15 minutes, and even the right password is refused meanwhile) and
    is audited as `action`. Call it inside a transaction that is COMMITTED on a False answer, so
    the counter is kept. Never raises for a wrong password."""
    locked = cred.locked_until is not None and cred.locked_until > now
    correct = isinstance(current_password, str) and verify_password(
        cred.password_hash, current_password)
    if correct and not locked:
        return True
    if not locked:
        cred.failed_attempts += 1
        if cred.failed_attempts >= MAX_FAILURES:
            cred.locked_until, cred.failed_attempts = now + LOCK_FOR, 0
        cred.save(update_fields=["failed_attempts", "locked_until", "updated_at"])
    _audit(cred.actor.public_id, action, AuditOutcome.DENIED,
           "locked" if locked else "bad_password")
    return False


@dataclass(frozen=True)
class PasswordChange:
    """The outcome of change_password. `token` is a fresh session for the person who changed it
    (every other session was ended); it is empty when the current password was wrong."""
    ok: bool
    token: str = ""
    expires_at: dt.datetime | None = None


def change_password(
    actor_public_id: str, *, current_password: str, new_password: str,
    clock: Clock | None = None, second_step_at: int = 0,
) -> PasswordChange:
    """A signed-in person changes their own password. The CURRENT password must be right (a stolen
    session alone is not enough); wrong guesses count towards the same lockout as sign-in. Success
    ends every session, gives this one a fresh token, and emails a notice to a verified address.

    Returns ok=False for a wrong current password so the failure is committed with its counter."""
    now = utc_now(clock)
    ctx = require_context()
    with transaction.atomic():
        cred = Credential.objects.select_for_update().select_related("actor").filter(
            cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, actor__public_id=actor_public_id).first()
        if cred is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if not check_current_password(cred, current_password, now, "auth.change_password"):
            return PasswordChange(ok=False)
        if not isinstance(new_password, str) or new_password == current_password:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["new_password"])
        check_password_rules(new_password, cred.login)
        cred.password_hash = hash_password(new_password)
        cred.failed_attempts, cred.locked_until = 0, None
        cred.session_epoch += 1
        cred.password_changed_at = now
        cred.save()
        _audit(actor_public_id, "auth.change_password", AuditOutcome.ALLOWED)
        if cred.email and cred.email_verified_at is not None:
            queue_email(kind="password_changed", to_address=cred.email,   # approved wording
                        language=preferred_language(actor=cred.actor))
        token = issue_token(       # this session keeps its proved second step (DEV-380)
            tenant_public_id=Tenant.objects.get(id=ctx.tenant_id).public_id,
            actor_public_id=actor_public_id, epoch=cred.session_epoch, now=now,
            second_step_at=second_step_at, session=carry_session(cred, now, TOKEN_LIFETIME))
        return PasswordChange(ok=True, token=token, expires_at=now + TOKEN_LIFETIME)


def set_password(
    actor_public_id: str,
    *,
    login: str,
    password: str,
    by: str,
    email: str | None = None,
    clock: Clock | None = None,
) -> None:
    """Create or change an actor's password login. Changing it signs them out everywhere.
    `email` (optional) sets where their mail goes; a changed address is unverified again."""
    login_id = login.strip().lower()
    if not login_id or len(login_id) > 128:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["login"])
    check_password_rules(password, login_id)
    ctx = require_context()
    now = utc_now(clock)
    with transaction.atomic():
        actor = Actor.objects.filter(
            public_id=actor_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
        if actor is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        cred = Credential.objects.select_for_update().filter(actor=actor).first()
        try:
            with transaction.atomic():
                new_email = email.strip().lower() if email else None
                if cred is None:
                    Credential.objects.create(
                        actor=actor, login=login_id, password_hash=hash_password(password),
                        password_changed_at=now, email=new_email or "")
                else:
                    cred.login, cred.password_hash = login_id, hash_password(password)
                    cred.failed_attempts, cred.locked_until = 0, None
                    cred.session_epoch += 1
                    cred.password_changed_at = now
                    if new_email is not None and new_email != cred.email:
                        cred.email, cred.email_verified_at = new_email, None
                    cred.save()
        except IntegrityError:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None   # login already taken
        record(actor_ref=by, action="auth.set_password", object_type="actor",
               object_ref=actor_public_id, outcome=AuditOutcome.ALLOWED)
