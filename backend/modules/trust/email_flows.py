"""Email verification and password reset, using one-time links sent by email.

Rules
- A link carries "<tenant id>.<secret>". Only a hash of the secret is stored. A link works once,
  expires (48 hours to verify, 1 hour to reset), and a newer link cancels the older one.
- Asking for a reset NEVER reveals whether an account exists: the answer is always the same.
  A reset email is only sent to an address the person has verified.
- Resetting a password signs the person out everywhere and clears any lockout.
- A bad, used or expired link gives one generic error. Tokens and passwords never reach the
  audit log or the application log.
- Rate limits: a verification email at most once a minute and 5 a day per person; at most 3 reset
  emails an hour per person.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import secrets
from dataclasses import dataclass
from typing import Any

from django.conf import settings

from foundation.cell_context import build_context, require_context, tenant_transaction
from foundation.crypto import CryptoError, decrypt, encrypt
from foundation.errors import ErrorCode, ZoikoError
from foundation.mail import (
    cancel_queued,
    clean_address,
    mask_address,
    queue_email,
    queued_since,
)
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .auth import (
    SIGN_IN_WHILE_SUSPENDED,
    check_current_password,
    check_password_rules,
    may_use_while_suspended,
    set_password,
)
from .models import (
    Actor,
    ActorType,
    AuthToken,
    Credential,
    RoleAssignment,
    Status,
    Tenant,
    TenantType,
    TokenPurpose,
)
from .people import preferred_language
from .services import active_roles

VERIFY_TTL = dt.timedelta(hours=48)
RESET_TTL = dt.timedelta(hours=1)
INVITE_TTL = dt.timedelta(days=7)
UNDO_TTL = dt.timedelta(days=7)      # an email change can be undone from the old address (AT-02)
RESEND_MIN_GAP = dt.timedelta(seconds=60)
VERIFY_PER_DAY = 5
RESET_PER_HOUR = 3


def app_url_for(actor: Actor) -> str:
    """Which web app a link in an email to this person should open: patients and guardians the
    patient app, Zoiko's own platform staff the platform console, doctors the doctor app, and
    everyone else the staff console."""
    if Tenant.objects.filter(id=actor.tenant_id, type=TenantType.PLATFORM).exists():
        return settings.PLATFORM_APP_URL
    if actor.actor_type in (ActorType.PATIENT, ActorType.PROXY):
        return settings.PATIENT_APP_URL
    if actor.actor_type == ActorType.CLINICIAN:
        return settings.CLINICIAN_APP_URL
    # Payers, employers and lab, pharmacy and home-care partners have their own app (DEV-158).
    if actor.actor_type in (ActorType.PAYER_USER, ActorType.EMPLOYER_USER) or (
            RoleAssignment.objects.filter(
                actor=actor, role__role_code__in=("R05", "R06", "R09", "R10")).exists()):
        return settings.PARTNER_APP_URL
    return settings.STAFF_APP_URL


def _bad_link() -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["token"])


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _audit(actor: str, action: str) -> None:
    record(actor_ref=actor, action=action, object_type="actor", object_ref=actor,
           outcome=AuditOutcome.ALLOWED)


def _restore_context(token_hash: str) -> str:
    return f"authtoken:{token_hash}:restore"


def _issue(actor: Actor, purpose: str, ttl: dt.timedelta, now: dt.datetime,
           *, restore: str = "") -> str:
    """Create a new link for this person and cancel their older unused ones of the same kind. An
    undo link keeps the address to put back and never cancels an earlier one: a second change
    must not take the first owner's way back away (AT-02)."""
    ctx = require_context()
    if purpose != TokenPurpose.UNDO_EMAIL:
        AuthToken.objects.filter(actor=actor, purpose=purpose, used_at__isnull=True
                                 ).update(used_at=now)
    secret = secrets.token_urlsafe(32)
    hashed = _hash(secret)
    AuthToken.objects.create(
        actor=actor, purpose=purpose, token_hash=hashed, expires_at=now + ttl,
        restore_enc=encrypt(restore, tenant_id=ctx.tenant_id, context=_restore_context(hashed))
        if restore else "")
    tenant = Tenant.objects.get(id=ctx.tenant_id)
    return f"{tenant.public_id}.{secret}"


def _open(token: str, purpose: str | tuple[str, ...], now: dt.datetime) -> tuple[AuthToken, Any]:
    """Find a live token inside ITS tenant (already bound by the caller). Raises a generic error."""
    secret = token.partition(".")[2]
    ctx = require_context()
    purposes = (purpose,) if isinstance(purpose, str) else purpose
    row = (
        AuthToken.objects.select_for_update().select_related("actor")
        .filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,     # explicit, as well as RLS
                purpose__in=purposes, token_hash=_hash(secret), used_at__isnull=True,
                expires_at__gt=now).first()
        if secret else None
    )
    if row is None:
        raise _bad_link()
    return row, Credential.objects.filter(actor=row.actor).first()


def _may_reset(tenant: Tenant, actor: Actor, now: dt.datetime) -> bool:
    """Whose password may be reset: anyone's while the customer is active; while it is suspended
    only those who may still sign in to use their rights (GHE-04 AT-30, DEV-767)."""
    if tenant.status == Status.ACTIVE:
        return True
    return may_use_while_suspended(
        actor.actor_type, [r for r, _ in active_roles(actor.public_id, at=now)])


def _tenant_for(token: str, *, suspended_ok: bool = False) -> Tenant:
    tenant_public_id = token.partition(".")[0]
    tenant = Tenant.objects.filter(
        public_id=tenant_public_id, cell_id=settings.ZOIKO_CELL_ID,
        status__in=SIGN_IN_WHILE_SUSPENDED if suspended_ok else (Status.ACTIVE,)).first()
    if tenant is None or "." not in token:
        raise _bad_link()
    return tenant


# ------------------------------------------------------------------ verification
def send_verification(actor_public_id: str, *, clock: Clock | None = None) -> bool:
    """Email a verification link to the person's address. Needs a bound tenant and a transaction.
    Returns False if the address is already verified."""
    now = utc_now(clock)
    ctx = require_context()
    actor = Actor.objects.filter(
        public_id=actor_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    cred = Credential.objects.filter(actor=actor).first() if actor else None
    if actor is None or cred is None or not cred.email:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["email"])
    if cred.email_verified_at is not None:
        return False
    sent = AuthToken.objects.filter(actor=actor, purpose=TokenPurpose.VERIFY_EMAIL)
    last = sent.order_by("-created_at").values_list("created_at", flat=True).first()
    if (last and now - last < RESEND_MIN_GAP
            or sent.filter(created_at__gte=now - dt.timedelta(days=1)).count() >= VERIFY_PER_DAY):
        raise ZoikoError(ErrorCode.RATE_LIMITED)
    token = _issue(actor, TokenPurpose.VERIFY_EMAIL, VERIFY_TTL, now)
    link = f"{app_url_for(actor)}/?action=verify&token={token}"
    queue_email(kind="verify_email", to_address=cred.email, values={"link": link},
                language=preferred_language(actor=actor))
    _audit(actor.public_id, "auth.verification_sent")
    return True


def verify_email(token: str, *, clock: Clock | None = None) -> None:
    """Confirm an address from its link. One generic error for anything wrong with the link."""
    now = utc_now(clock)
    tenant = _tenant_for(token)
    with tenant_transaction(build_context(tenant.id)):
        row, cred = _open(token, TokenPurpose.VERIFY_EMAIL, now)
        if cred is None:
            raise _bad_link()
        row.used_at = now
        row.save(update_fields=["used_at", "updated_at"])
        cred.email_verified_at = now
        cred.save(update_fields=["email_verified_at", "updated_at"])
        _audit(row.actor.public_id, "auth.email_verified")


def verified_login_email_of_actor(actor_public_id: str) -> str | None:
    """The address on this login's credential, only if the person confirmed it by clicking our
    link, else None. For alerts to staff (DEV-310). Needs a bound tenant."""
    ctx = require_context()
    cred = Credential.objects.filter(
        actor__public_id=actor_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
        email_verified_at__isnull=False).first()
    return cred.email if cred is not None and cred.email else None


def login_email_of_actor(actor_public_id: str) -> str | None:
    """The address on this login's credential, whether confirmed or not, or None. For internal
    use (for example cancelling mail the person no longer wants); never returned to a screen.
    Needs a bound tenant."""
    ctx = require_context()
    cred = Credential.objects.filter(
        actor__public_id=actor_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    return cred.email if cred is not None and cred.email else None


def withdraw_email_verification(actor_public_id: str) -> str:
    """The address on this login reaches the wrong person (GHE-16 TC15/TC46): it stops counting as
    confirmed, so nothing more is emailed to it until the person confirms an address again. The
    address itself is kept (the person sees it and can change it). Returns the address that was
    confirmed, or "" when there was none. Needs a bound tenant."""
    ctx = require_context()
    cred = Credential.objects.filter(
        actor__public_id=actor_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    if cred is None or not cred.email or cred.email_verified_at is None:
        return ""
    cred.email_verified_at = None
    cred.save(update_fields=["email_verified_at", "updated_at"])
    return cred.email


def email_status(actor_public_id: str) -> dict[str, Any]:
    """For the app: a masked address and whether it is verified. Needs a bound tenant."""
    ctx = require_context()
    cred = Credential.objects.filter(
        actor__public_id=actor_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    if cred is None or not cred.email:
        return {"email": "", "verified": False}
    return {"email": mask_address(cred.email), "verified": cred.email_verified_at is not None}


def _undo_email_change(row: AuthToken, cred: Any, now: dt.datetime) -> None:
    """Put the old address back, confirmed (the link reached it), and cancel every other link this
    person has: a reset or verification sent to the address being removed, and later undo links."""
    try:
        old = decrypt(row.restore_enc, tenant_id=require_context().tenant_id,
                      context=_restore_context(row.token_hash))
    except CryptoError:
        raise _bad_link() from None
    taken_from = cred.email
    Credential.objects.filter(pk=cred.pk).update(email=old, email_verified_at=now, updated_at=now)
    AuthToken.objects.filter(actor=row.actor, used_at__isnull=True).exclude(pk=row.pk
                                                                          ).update(used_at=now)
    if taken_from and taken_from != old:
        cancel_queued(kind="verify_email", to_address=taken_from)
        cancel_queued(kind="reset_password", to_address=taken_from)
    _audit(row.actor.public_id, "auth.email_change_undone")


# ------------------------------------------------------------------ finishing a sign-up (AT-28)
def send_signup_link(cred: Any, *, clock: Clock | None = None) -> bool:
    """Email the link that finishes a patient's own sign-up (choose a password, valid 48 hours;
    using it proves the address is theirs). At most once a minute and 5 a day per person: too
    soon sends nothing, silently, so the answer on screen never changes (DEV-669)."""
    now = utc_now(clock)
    sent = AuthToken.objects.filter(actor=cred.actor, purpose=TokenPurpose.RESET_PASSWORD)
    last = sent.order_by("-created_at").values_list("created_at", flat=True).first()
    if (last and now - last < RESEND_MIN_GAP
            or sent.filter(created_at__gte=now - dt.timedelta(days=1)).count() >= VERIFY_PER_DAY):
        return False
    token = _issue(cred.actor, TokenPurpose.RESET_PASSWORD, VERIFY_TTL, now)
    queue_email(kind="finish_signup", to_address=cred.email,
                values={"link": f"{app_url_for(cred.actor)}/?action=finish&token={token}"},
                language=preferred_language(actor=cred.actor))
    _audit(cred.actor.public_id, "auth.signup_link_sent")
    return True


def tell_signup_attempt(cred: Any, tenant_name: str, *, clock: Clock | None = None) -> bool:
    """Someone tried to sign up with an address that already has an account: tell that address
    (only if it is confirmed), at most once an hour, and nothing else (DEV-669)."""
    now = utc_now(clock)
    if not cred.email or cred.email_verified_at is None:
        return False
    if queued_since(kind="signup_attempt", to_address=cred.email,
                    since=now - dt.timedelta(hours=1)):
        return False
    queue_email(kind="signup_attempt", to_address=cred.email, values={"tenant_name": tenant_name},
                language=preferred_language(actor=cred.actor))
    _audit(cred.actor.public_id, "auth.signup_attempt_told")
    return True


# ------------------------------------------------------------------ password reset
def request_password_reset(*, tenant_name: str, login: str, clock: Clock | None = None) -> None:
    """Send a reset link if (and only if) the account exists, is active, and has a verified
    address. Always returns normally, so the answer never reveals which case it was."""
    now = utc_now(clock)
    tenant = Tenant.objects.filter(
        cell_id=settings.ZOIKO_CELL_ID, name__iexact=tenant_name.strip(),
        status__in=SIGN_IN_WHILE_SUSPENDED).first() if tenant_name.strip() else None
    if tenant is None:
        return
    with tenant_transaction(build_context(tenant.id)):
        ctx = require_context()
        cred = Credential.objects.select_related("actor").filter(
            cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, login=login.strip().lower()).first()
        if (cred is None or not cred.email or cred.email_verified_at is None
                or cred.actor.status != Status.ACTIVE or not _may_reset(tenant, cred.actor, now)):
            return
        recent = AuthToken.objects.filter(
            actor=cred.actor, purpose=TokenPurpose.RESET_PASSWORD,
            created_at__gte=now - dt.timedelta(hours=1)).count()
        if recent >= RESET_PER_HOUR:
            return
        token = _issue(cred.actor, TokenPurpose.RESET_PASSWORD, RESET_TTL, now)
        link = f"{app_url_for(cred.actor)}/?action=reset&token={token}"
        queue_email(kind="reset_password", to_address=cred.email, values={"link": link},
                    language=preferred_language(actor=cred.actor))
        _audit(cred.actor.public_id, "auth.reset_requested")


@dataclass(frozen=True)
class EmailChange:
    """The outcome of set_email. ok=False means the current password was wrong (and that was
    counted); `sent` says whether the verification email could be queued right now."""
    ok: bool
    sent: bool = False


def set_email(
    actor_public_id: str, *, new_email: str, current_password: str, clock: Clock | None = None
) -> EmailChange:
    """A signed-in person sets or changes where their mail goes. Needs the CURRENT password (a
    stolen open session must not be able to redirect password-reset mail). The new address starts
    UNVERIFIED and gets a verification link; the old address, if it was verified, is told.
    Needs a bound tenant and a transaction. Returns ok=False for a wrong password."""
    now = utc_now(clock)
    address = clean_address(new_email)
    ctx = require_context()
    cred = Credential.objects.select_for_update().select_related("actor").filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, actor__public_id=actor_public_id).first()
    if cred is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if not check_current_password(cred, current_password, now, "auth.set_email"):
        return EmailChange(ok=False)
    old, was_verified = cred.email, cred.email_verified_at is not None
    if address == old:
        sent = False if was_verified else _try_send_verification(actor_public_id, clock)
        return EmailChange(ok=True, sent=sent)
    cred.email, cred.email_verified_at = address, None
    cred.save(update_fields=["email", "email_verified_at", "updated_at"])
    AuthToken.objects.filter(actor=cred.actor, purpose=TokenPurpose.VERIFY_EMAIL,
                             used_at__isnull=True).update(used_at=now)
    _audit(actor_public_id, "auth.email_changed")
    if old and was_verified:
        # The old address can undo it for 7 days (AT-02, DEV-668): whoever holds a stolen session
        # or the new address cannot take the account away from the person who had it.
        undo = _issue(cred.actor, TokenPurpose.UNDO_EMAIL, UNDO_TTL, now, restore=old)
        queue_email(kind="email_changed", to_address=old,
                    values={"masked_address": mask_address(address),
                            "link": f"{app_url_for(cred.actor)}/?action=undo&token={undo}"},
                    language=preferred_language(actor=cred.actor))
    return EmailChange(ok=True, sent=_try_send_verification(actor_public_id, clock))


def _try_send_verification(actor_public_id: str, clock: Clock | None) -> bool:
    """Queue the verification link; a rate-limit answer means "not now", not a failure."""
    try:
        return send_verification(actor_public_id, clock=clock)
    except ZoikoError as exc:
        if exc.code == ErrorCode.RATE_LIMITED:
            return False
        raise


def send_invitation(
    actor_public_id: str, *, organization_name: str, role_label: str, clock: Clock | None = None
) -> None:
    """Email a new staff member a link to choose their own password (valid 7 days). Needs a bound
    tenant and a transaction. Limited to once a minute and 5 a day per person."""
    now = utc_now(clock)
    ctx = require_context()
    actor = Actor.objects.filter(
        public_id=actor_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    cred = Credential.objects.filter(actor=actor).first() if actor else None
    if actor is None or cred is None or not cred.email:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["email"])
    sent = AuthToken.objects.filter(actor=actor, purpose=TokenPurpose.RESET_PASSWORD)
    last = sent.order_by("-created_at").values_list("created_at", flat=True).first()
    if (last and now - last < RESEND_MIN_GAP
            or sent.filter(created_at__gte=now - dt.timedelta(days=1)).count() >= VERIFY_PER_DAY):
        raise ZoikoError(ErrorCode.RATE_LIMITED)
    token = _issue(actor, TokenPurpose.RESET_PASSWORD, INVITE_TTL, now)
    # A doctor belongs in the doctor app, everyone else in the staff console.
    # Its own action, so the page welcomes a new person instead of "your password was changed";
    # the server step is the same as a reset (the token's purpose decides what it may do).
    link = f"{app_url_for(actor)}/?action=invite&token={token}"
    # Sign-in asks for the ORGANIZATION (the customer), not the site named in the invitation.
    tenant_name = Tenant.objects.get(id=ctx.tenant_id).name
    queue_email(kind="invite_staff", to_address=cred.email, values={
        "organization_name": organization_name, "role_label": role_label, "link": link,
        "tenant_name": tenant_name, "login": cred.email})
    _audit(actor.public_id, "auth.invitation_sent")


def reset_password(token: str, new_password: str, *, clock: Clock | None = None) -> None:
    """Choose a new password from a reset link, or from the link that undoes an email change
    (AT-02: the old address is put back as confirmed, and every other link is cancelled). The
    link is only used up if the password is accepted. Signs the person out everywhere."""
    now = utc_now(clock)
    tenant = _tenant_for(token, suspended_ok=True)
    with tenant_transaction(build_context(tenant.id)):
        row, cred = _open(token, (TokenPurpose.RESET_PASSWORD, TokenPurpose.UNDO_EMAIL), now)
        if (cred is None or row.actor.status != Status.ACTIVE
                or not _may_reset(tenant, row.actor, now)):
            raise _bad_link()
        check_password_rules(new_password, cred.login)       # refused BEFORE the link is used up
        if row.purpose == TokenPurpose.UNDO_EMAIL:
            _undo_email_change(row, cred, now)
        set_password(row.actor.public_id, login=cred.login, password=new_password,
                     by=row.actor.public_id, clock=clock)
        AuthToken.objects.filter(
            actor=row.actor, purpose=TokenPurpose.RESET_PASSWORD, used_at__isnull=True
        ).update(used_at=now)
        # The link only ever went to this person's address, so using it proves they own it.
        Credential.objects.filter(actor=row.actor, email__gt="", email_verified_at__isnull=True
                                  ).update(email_verified_at=now)
        Credential.objects.filter(actor=row.actor, signup_pending=True).update(
            signup_pending=False)                     # a sign-up is finished (AT-28)
        row.used_at = now
        row.save(update_fields=["used_at", "updated_at"])
        _audit(row.actor.public_id, "auth.password_reset")
