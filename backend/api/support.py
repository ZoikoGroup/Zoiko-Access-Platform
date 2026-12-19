"""Shared plumbing for the HTTP endpoints: login, tenant binding, request parsing."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from functools import wraps
from typing import Any

from django.http import HttpRequest, HttpResponse, JsonResponse

from foundation.cell_context import bind_context, require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.request_context import (
    get_stated_purpose,
    reset_audit_extra,
    reset_sign_in_session,
    set_audit_extra,
    set_sign_in_session,
)
from modules.jurisdiction import api as jurisdiction
from modules.policy import api as policy
from modules.trust import api as trust

# Why a person is acting, decided from the kind of login. The real login will carry this.
PURPOSE_BY_ACTOR_TYPE = {  # fallback only, see purpose_for
    "patient": "SELF_SERVICE",
    "proxy": "SELF_SERVICE",
    "clinician": "DIRECT_CARE",
    "facility_user": "OPERATIONS",
    "payer_user": "PAYMENT_COVERAGE",
    "employer_user": "PROGRAM_ADMIN",
    "workload": "INTEGRATION",
    "support": "SUPPORT",
}

# Which app a person belongs in. Decided from the kind of login and the roles they hold.
OPERATIONS_ROLES = frozenset({"R04", "R11", "R12", "R13"})


PLATFORM_ROLES = frozenset({"R11", "R12"})


def home_for(actor_type: str, role_codes: list[str], tenant_type: str = "") -> str:
    """patient | platform | operations | clinician | payer | employer | partner | developer | none

    "platform" is Zoiko's own staff: R11 or R12 in a tenant of type `platform`. The same roles in
    a customer's tenant belong to the customer's operations area instead."""
    roles = set(role_codes)
    if tenant_type == "platform" and roles & PLATFORM_ROLES:
        return "platform"
    if actor_type in ("patient", "proxy") or roles & {"R01", "R02"}:
        return "patient"
    if roles & OPERATIONS_ROLES:
        return "operations"
    if "R03" in roles:
        return "clinician"
    if "R07" in roles:
        return "payer"
    if "R08" in roles:
        return "employer"
    if roles & {"R05", "R06", "R09"}:
        return "partner"
    if "R10" in roles:
        return "developer"      # the partner developer console (DEV-161)
    return "none"


View = Callable[..., HttpResponse]


def require_feature(capability: str) -> None:
    """Refuse (or report) a feature the customer's country pack does not switch on, where the
    capability depends on what is asked for and so cannot sit in the route table of
    `capability_gate.py` (DEV-383): a lab order needs `diagnostics`, any other request
    `record_exchange`; emergency access needs `emergency_access`. Follows the same
    ZOIKO_PACK_GATING mode as that table (enforce, report or off). Reading what already exists is
    never gated: only starting something new."""
    from . import capability_gate

    if capability not in jurisdiction.CAPABILITIES:
        raise ValueError(f"unknown capability {capability!r}")       # a coding mistake, not input
    capability_gate.require(capability, require_context().tenant_id)


def require_user_fit(capability: str, auth: Any) -> None:
    """The roles, specialties and age limit of a capability's approved statement, for the person
    asking (GHE-08 AT07). Call it beside `require_feature` where a new booking, thread, referral or
    exchange is started: those routes are not in the route table, which would apply it."""
    from . import capability_gate

    capability_gate.require_user_fit(capability, auth)


def require_patient_age(capability: str, person_ref: str) -> None:
    """The age limit of a capability's approved statement, for the patient a request is about
    (GHE-08 AT07, DEV-704). Call it once the caller is allowed to act for that patient."""
    from . import capability_gate

    capability_gate.require_patient_age(capability, person_ref)


def endpoint(
    *methods: str, during_set_up: bool = False, while_suspended: bool = False,
) -> Callable[[View], Callable[..., HttpResponse]]:
    """Wrap a view: only these methods, only a logged-in actor, tenant bound for its duration.

    A staff login whose customer requires two-step sign-in, and who has not set it up yet, may use
    only the views marked `during_set_up` (setting it up, who am I, sign out): everything else is
    STEP_UP_REQUIRED with the field "two_step_set_up" (DEV-380).

    While a customer is suspended, only the views marked `while_suspended` answer (signing in and
    out, and data-rights requests): everything else is POLICY_DENIED with the field "suspended"
    (DEV-603)."""

    def wrap(view: View) -> Callable[..., HttpResponse]:
        @wraps(view)
        def run(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            if request.method not in methods:
                response = JsonResponse({"code": "METHOD_NOT_ALLOWED"}, status=405)
                response["Allow"] = ", ".join(methods)
                return response
            header = request.headers.get("Authorization") or ""
            auth = trust.authenticate(header or None)
            if auth.restricted and not while_suspended:
                raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["suspended"])
            if auth.must_set_up_two_step and not during_set_up:
                raise ZoikoError(ErrorCode.STEP_UP_REQUIRED, fields=["two_step_set_up"])
            # Is this feature switched on for the customer's market (DEV-383)? One table, every
            # endpoint: api/capability_gate.py.
            from .capability_gate import check as capability_check

            capability_check(request, auth)
            _rate_limit(request, auth)
            # What the audit record keeps about this person: their kind of login, which session
            # (a fingerprint of the token, never the token) and the reason they stated.
            token = set_audit_extra({
                "actor_ref": auth.actor_public_id, "actor_kind": auth.actor_type,
                "purpose_code": purpose_for(auth),
                "session_ref": hashlib.sha256(header.encode()).hexdigest()[:16],
            })
            session = set_sign_in_session(auth.session_ref)
            try:
                with bind_context(auth.context):
                    return view(request, auth, *args, **kwargs)
            finally:
                reset_sign_in_session(session)
                reset_audit_extra(token)

        run.allowed_methods = methods  # type: ignore[attr-defined]  # read by api/openapi.py
        return run

    return wrap


def _rate_limit(request: HttpRequest, auth: trust.Authenticated) -> None:
    """Per signed-in login (reading and changing apart), per customer and per region (DEV-387,
    DEV-591). Safety-critical routes have their own budget and never count towards the customer
    or region caps. foundation/ratelimit.py."""
    from foundation.ratelimit import RateLimited, check, kinds_for

    match = getattr(request, "resolver_match", None)
    route = (match.route if match is not None else "").removeprefix("api/v1/")
    verdict = check(kinds_for(route, str(request.method), auth.actor_public_id,
                              str(auth.context.tenant_id), str(auth.context.cell_id)))
    if not verdict.allowed:
        raise RateLimited(verdict.retry_after)


def require_recent_second_step(auth: trust.Authenticated) -> None:
    """Before a risky action: a login with two-step sign-in on must have proved its code within
    the last 15 minutes, or it is asked again (STEP_UP_REQUIRED, field "two_step"; the app asks
    for the code, POSTs auth/two-step/recheck and retries). Logins without it pass (DEV-380)."""
    if trust.two_step_needs_recheck(
            two_step_on=auth.two_step_on, second_step_at=auth.second_step_at):
        raise ZoikoError(ErrorCode.STEP_UP_REQUIRED, fields=["two_step"])


def json_body(request: HttpRequest) -> dict[str, Any]:
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED) from None
    if not isinstance(data, dict):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED)
    return data


def text(body: dict[str, Any], key: str, required: bool = True) -> str:
    value = body.get(key, "")
    if not isinstance(value, str) or (required and not value.strip()):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[key])
    return value.strip()


# Why a person is acting, from the roles they hold (first match wins). The kind of login is only a
# fallback for people with no role yet. A person holding several roles gets ONE purpose per
# request; they cannot act under two at once.
PURPOSE_BY_ROLE = (
    ("R12", "SAFETY_REVIEW"), ("R11", "SUPPORT"), ("R10", "INTEGRATION"), ("R13", "OPERATIONS"),
    ("R04", "OPERATIONS"),
    ("R03", "DIRECT_CARE"), ("R07", "PAYMENT_COVERAGE"), ("R08", "PROGRAM_ADMIN"),
    ("R05", "OPERATIONS"), ("R06", "OPERATIONS"), ("R09", "OPERATIONS"),
    ("R02", "SELF_SERVICE"), ("R01", "SELF_SERVICE"),
)


def purpose_for(auth: trust.Authenticated) -> str:
    """The reason this request is made. A person may state it (the doctor app sends it); the
    policy engine then refuses it unless one of their roles may act under it. With none stated,
    the default for their role is used."""
    stated = get_stated_purpose()
    if stated:
        return stated
    for role, purpose in PURPOSE_BY_ROLE:
        if role in auth.roles:
            return purpose
    return PURPOSE_BY_ACTOR_TYPE.get(auth.actor_type, "OPERATIONS")


def held_organizations(auth: trust.Authenticated) -> list[str]:
    """Organizations where this login holds an active role (needs a transaction)."""
    from foundation.cell_context import tenant_transaction

    with tenant_transaction():
        return sorted({org for _, org in trust.active_roles(auth.actor_public_id)})


def is_allowed(auth: trust.Authenticated, operation: str, **kwargs: Any) -> bool:
    """Ask the policy engine. A denial is recorded, then reported as False."""
    try:
        policy.authorize(
            actor_public_id=auth.actor_public_id, operation=operation,
            purpose_code=purpose_for(auth), announce=False, **kwargs,
        )
    except ZoikoError:
        return False
    return True


def allowed_among(
    auth: trust.Authenticated, operation: str, subject_refs: Iterable[str], **kwargs: Any
) -> set[str]:
    """`is_allowed` for a list of patients, asked in one go: use it wherever a list is filtered.
    Each patient still gets their own stored decision and audit event."""
    refs = sorted({r for r in subject_refs if r})
    return policy.allowed_among(
        actor_public_id=auth.actor_public_id, operation=operation,
        purpose_code=purpose_for(auth), subject_refs=refs, **kwargs)
