"""Certifying a partner's interface before any clinic may use it (GHE-13 T-47, T-48; DEV-230).

    enrol (support, R11) -> sandbox --certify (safety officer, R12)--> certified
        --go live (a support officer who neither enrolled nor certified it)--> live
    sandbox | certified | live --suspend (R11 or R12, with a reason)--> suspended

Three different people stand behind a live partner: who enrolled it, who certified it and who put it
live. A certification belongs to one PROFILE VERSION of the partner's interface: an adapter that
reports a version nobody certified counts as not live (T-48), so a material change needs certifying
again. Rows live in Zoiko's platform space, like country packs. The pretend partner (development
only, synthetic data) needs no certification.

TEMPORARY (please confirm): support and safety officers stand in for the real approvers (partner
management, clinical safety, security), as they do for country packs (DEV-128).
"""
from __future__ import annotations

import re
from typing import Any

from django.db import IntegrityError, transaction

from foundation.cell_context import require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy

from . import adapters, approvals
from .models import (
    ApplicationStatus,
    CertificationApplication,
    CertStage,
    ConnectorCertification,
)

_NOTE = re.compile(r"^[^\x00-\x1f]{3,300}$")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def profile_of(key: str) -> str:
    """The profile version the adapter in this deployment speaks ("1" when it does not say)."""
    adapter = adapters.get(key)
    if adapter is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return str(getattr(adapter, "profile_version", "1"))[:32]


def auth_of(key: str) -> str:
    """How the partner authenticates, as its adapter declares it ("" when it does not say)."""
    adapter = adapters.get(key)
    if adapter is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return str(getattr(adapter, "auth_scheme", "") or "")[:40]


def _this(key: str) -> dict[str, str]:
    """The certification the adapter needs TODAY: its key, version and way of authenticating."""
    return {"connector_key": key, "profile_version": profile_of(key), "auth_scheme": auth_of(key)}


# T-48 (DEV-612): the ways a partner may authenticate, and the automated compatibility check.
AUTH_SCHEMES = ("", "hmac_sha256", "oauth2_client_credentials", "mtls", "api_key")


def _major(version: str) -> str:
    return version.split(".", 1)[0]


def compatibility(key: str, clock: Any = None) -> dict[str, Any]:
    """Check the adapter this deployment has against the rules and against the partner's last
    LIVE certification (T-48, DEV-612). Problems block certification. The risk of the change
    decides the path: `new` (never certified) and `high` (another way of authenticating, another
    major version, or no longer honouring our key) start again in the sandbox; `low` (a minor
    version, same authentication, same idempotence) may be carried over by a safety officer.
    Call with the platform tenant bound."""
    from foundation.timeutil import utc_now

    adapter = adapters.get(key)
    if adapter is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    version, auth = profile_of(key), auth_of(key)
    problems = []
    if not callable(getattr(adapter, "submit", None)):
        problems.append("no_submit")
    if not callable(getattr(adapter, "query", None)):
        problems.append("no_query")
    idempotent = getattr(adapter, "idempotent", None)
    if not isinstance(idempotent, bool):
        problems.append("idempotence_unstated")
    if auth not in AUTH_SCHEMES:
        problems.append("unknown_auth_scheme")
    if not re.match(r"^[A-Za-z0-9._-]{1,32}$", version):
        problems.append("bad_profile_version")
    before = (ConnectorCertification.objects.filter(
        connector_key=key, stage=CertStage.LIVE, **_scope())
        .exclude(profile_version=version, auth_scheme=auth).order_by("-created_at").first())
    reasons: list[str] = []
    if before is None:
        risk = "new"
    else:
        if before.auth_scheme != auth:
            reasons.append("auth_changed")
        if _major(before.profile_version) != _major(version):
            reasons.append("major_version_changed")
        if before.idempotent is True and idempotent is not True:
            reasons.append("idempotence_lost")
        risk = "high" if reasons else "low"
    return {"ok": not problems, "problems": problems, "risk": risk, "reasons": reasons,
            "against": ({"profile_version": before.profile_version,
                         "auth_scheme": before.auth_scheme} if before else None),
            "profile_version": version, "auth_scheme": auth,
            "checked_at": utc_now(clock).isoformat()}


def cert_dict(row: ConnectorCertification) -> dict[str, Any]:
    return {"public_id": row.public_id, "connector_key": row.connector_key,
            "profile_version": row.profile_version, "stage": row.stage,
            "enrolled_by": row.enrolled_by_ref, "certified_by": row.certified_by_ref,
            "live_by": row.live_by_ref, "note": row.note, "created_at": row.created_at.isoformat(),
            "regions": list(row.regions or []), "use_cases": list(row.use_cases or []),
            "contract_ref": row.contract_ref, "scoped": _scoped(row),
            "max_response_ms": row.max_response_ms, "failures_to_open": row.failures_to_open,
            "auth_scheme": row.auth_scheme, "compatibility": dict(row.compatibility or {}),
            "carried_from_version": row.carried_from_version or None,
            "approvals": approvals.summary(row), "signed": approvals.verified(row)}


# T-44 (DEV-611): what a certification may cover.
USE_CASES = ("booking", "lab_order", "pharmacy_request", "homecare_referral")
_REGION = re.compile(r"^[A-Z]{2}$")
_CONTRACT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{2,39}$")


def _scoped(row: ConnectorCertification) -> bool:
    return bool(row.regions and row.use_cases and row.contract_ref)


def _clean_scope(
    regions: Any, use_cases: Any, contract_ref: Any,
) -> tuple[list[str], list[str], str]:
    if (not isinstance(regions, list) or not 1 <= len(regions) <= 30
            or not all(isinstance(r, str) and _REGION.match(r) for r in regions)):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["regions"])
    if (not isinstance(use_cases, list) or not use_cases
            or not all(u in USE_CASES for u in use_cases)):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["use_cases"])
    if not isinstance(contract_ref, str) or not _CONTRACT.match(contract_ref):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["contract_ref"])
    return sorted(set(regions)), sorted(set(use_cases)), contract_ref


def _clean_terms(max_response_ms: Any, failures_to_open: Any) -> tuple[int | None, int | None]:
    """The contract's speed terms (DEV-644): an answer within 100 ms to 2 minutes, and 1 to 20
    bad calls in a row before the circuit opens. Either may be left out (None)."""
    def whole(value: Any, low: int, high: int, field: str) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])
        return value
    return (whole(max_response_ms, 100, 120_000, "max_response_ms"),
            whole(failures_to_open, 1, 20, "failures_to_open"))


def set_scope(*, key: str, regions: Any, use_cases: Any, contract_ref: Any,
              actor_public_id: str, decision: policy.Decision,
              organization_ref: str | None, max_response_ms: Any = None,
              failures_to_open: Any = None) -> dict[str, Any]:
    """Support says what the certification covers, while it is still in the sandbox (T-44,
    DEV-611): the safety officer then certifies exactly that. After certification it cannot
    change: a wider use needs a new certification (a new profile version, or suspend and enrol)."""
    _check(decision, actor_public_id, "write:platform", organization_ref, frozenset({"R11"}))
    clean = _clean_scope(regions, use_cases, contract_ref)
    terms = _clean_terms(max_response_ms, failures_to_open)
    with transaction.atomic():
        row = _current(key)
        if row.stage != CertStage.SANDBOX:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.regions, row.use_cases, row.contract_ref = clean
        row.max_response_ms, row.failures_to_open = terms
        row.entity_version += 1
        row.save(update_fields=["regions", "use_cases", "contract_ref", "max_response_ms",
                                "failures_to_open", "entity_version", "updated_at"])
        _audit(actor_public_id, "scoped", row)
        return cert_dict(row)


def _check(decision: policy.Decision, actor: str, operation: str, org: str | None,
           roles: frozenset[str]) -> None:
    policy.check_receipt(decision, actor_public_id=actor, operation=operation,
                         organization_public_id=org)
    if decision.role_code not in roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)


def _audit(actor: str, action: str, row: ConnectorCertification) -> None:
    record(actor_ref=actor, action=f"connector.cert_{action}", object_type="connector",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED, reason_code=row.stage)


def _current(key: str) -> ConnectorCertification:
    row = ConnectorCertification.objects.select_for_update().filter(
        **_this(key), **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row


def enrol(*, key: str, actor_public_id: str, decision: policy.Decision,
          organization_ref: str | None, scope: dict[str, Any] | None = None) -> dict[str, Any]:
    """Start the adapter's current profile version in the sandbox (support only). Its scope
    (regions, use cases, contract) may be given now or later with set_scope (T-44, DEV-611)."""
    _check(decision, actor_public_id, "write:platform", organization_ref, frozenset({"R11"}))
    if adapters.is_simulated(key):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["key"])   # needs no certificate
    regions, use_cases, contract = (
        _clean_scope(scope.get("regions"), scope.get("use_cases"), scope.get("contract_ref"))
        if scope else ([], [], ""))
    this = _this(key)
    checked = compatibility(key)                   # T-48: recorded with the certification
    try:
        with transaction.atomic():
            row = ConnectorCertification(**this, enrolled_by_ref=actor_public_id, regions=regions,
                                         use_cases=use_cases, contract_ref=contract,
                                         idempotent=getattr(adapters.get(key), "idempotent", None),
                                         compatibility=checked, **_scope())
            row.save()
            approvals.add(row, "enrolled", actor_public_id)
            row.save(update_fields=["approvals", "updated_at"])
    except IntegrityError:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None
    _audit(actor_public_id, "enrolled", row)
    return cert_dict(row)


def certify(*, key: str, actor_public_id: str, decision: policy.Decision,
            organization_ref: str | None) -> dict[str, Any]:
    """A safety officer, not the one who enrolled it, certifies the sandbox results."""
    _check(decision, actor_public_id, "attest:platform", organization_ref, frozenset({"R12"}))
    with transaction.atomic():
        row = _current(key)
        if row.stage != CertStage.SANDBOX:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if not _scoped(row):              # T-44: a certificate always says what it covers
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["scope"])
        if not (row.compatibility or {}).get("ok"):   # T-48: the automated check must pass
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["compatibility"])
        if actor_public_id == row.enrolled_by_ref:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        row.stage, row.certified_by_ref = CertStage.CERTIFIED, actor_public_id
        approvals.add(row, "certified", actor_public_id)
        row.save(update_fields=["stage", "certified_by_ref", "approvals", "updated_at"])
        _audit(actor_public_id, "certified", row)
        return cert_dict(row)


def go_live(*, key: str, actor_public_id: str, decision: policy.Decision,
            organization_ref: str | None) -> dict[str, Any]:
    """A support officer who neither enrolled nor certified it puts it live."""
    _check(decision, actor_public_id, "write:platform", organization_ref, frozenset({"R11"}))
    with transaction.atomic():
        row = _current(key)
        if row.stage != CertStage.CERTIFIED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if not _scoped(row):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["scope"])
        if actor_public_id in (row.enrolled_by_ref, row.certified_by_ref):
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        if not approvals.verified(row):   # T-47: the two earlier approvals must still hold
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        row.stage, row.live_by_ref = CertStage.LIVE, actor_public_id
        approvals.add(row, "live", actor_public_id)
        row.save(update_fields=["stage", "live_by_ref", "approvals", "updated_at"])
        _audit(actor_public_id, "live", row)
        _requalified(row, actor_public_id)
        return cert_dict(row)


def _requalified(row: ConnectorCertification, actor_public_id: str) -> None:
    """AT54 (DEV-619): a partner that was live before under another version or way of
    authenticating has now been recertified and put live again. That is a requalification, and
    it starts the post-market follow-up a safety officer must record. A partner's first go-live
    is not one."""
    before = (ConnectorCertification.objects.filter(connector_key=row.connector_key, **_scope())
              .exclude(pk=row.pk).exclude(live_by_ref="").order_by("-created_at").first())
    if before is None:
        return
    from modules.trust import api as trust

    risk = (row.compatibility or {}).get("risk") or "unknown"
    how = (f"carried over from version {row.carried_from_version}" if row.carried_from_version
           else "certified again from the sandbox")
    trust.record_requalification(
        subject_kind="connector", subject=row.connector_key,
        subject_version=f"{row.profile_version} {row.auth_scheme}".strip()[:40],
        outcome="passed", trigger="change", actor_public_id=actor_public_id,
        note=(f"Version {row.profile_version} ({row.auth_scheme or 'no auth scheme'}) put live "
              f"after version {before.profile_version} "
              f"({before.auth_scheme or 'no auth scheme'}); change risk {risk}; {how}."))


def carry_over(*, key: str, actor_public_id: str, decision: policy.Decision,
               organization_ref: str | None) -> dict[str, Any]:
    """A LOW-risk change (T-48, DEV-612): a minor version that authenticates the same way and
    still honours our key, and passes the compatibility check, is certified by a safety officer
    on the strength of the live version before it, keeping that version's scope. It is not live
    until a support officer who is not the safety officer puts it live. Any other change starts
    again in the sandbox."""
    _check(decision, actor_public_id, "attest:platform", organization_ref, frozenset({"R12"}))
    if adapters.is_simulated(key):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["key"])
    checked = compatibility(key)
    if not checked["ok"]:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["compatibility"])
    if checked["risk"] != "low":
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)      # new or high risk: the sandbox again
    against = checked["against"]
    before = ConnectorCertification.objects.get(
        connector_key=key, profile_version=against["profile_version"],
        auth_scheme=against["auth_scheme"], stage=CertStage.LIVE, **_scope())
    try:
        with transaction.atomic():
            row = ConnectorCertification(
                **_this(key), stage=CertStage.CERTIFIED, enrolled_by_ref=actor_public_id,
                certified_by_ref=actor_public_id, regions=list(before.regions),
                use_cases=list(before.use_cases), contract_ref=before.contract_ref,
                idempotent=getattr(adapters.get(key), "idempotent", None),
                compatibility=checked, carried_from_version=before.profile_version, **_scope())
            row.save()
            approvals.add(row, "enrolled", actor_public_id)
            approvals.add(row, "certified", actor_public_id)
            row.save(update_fields=["approvals", "updated_at"])
    except IntegrityError:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None
    _audit(actor_public_id, "carried_over", row)
    return cert_dict(row)


def suspend(*, key: str, note: str, actor_public_id: str, decision: policy.Decision,
            organization_ref: str | None) -> dict[str, Any]:
    """Stopping is easier than starting: either kind of officer, with a reason."""
    operation = "attest:platform" if decision.role_code == "R12" else "write:platform"
    _check(decision, actor_public_id, operation, organization_ref, frozenset({"R11", "R12"}))
    text = " ".join((note or "").split())
    if not _NOTE.match(text):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    with transaction.atomic():
        row = _current(key)
        if row.stage == CertStage.SUSPENDED:
            return cert_dict(row)
        row.stage, row.note = CertStage.SUSPENDED, text
        row.save(update_fields=["stage", "note", "updated_at"])
        _audit(actor_public_id, "suspended", row)
        return cert_dict(row)


def overview() -> list[dict[str, Any]]:
    """Every adapter this deployment has, with the certification of its current version."""
    rows = {(r.connector_key, r.profile_version, r.auth_scheme): r
            for r in ConnectorCertification.objects.filter(**_scope())}
    from .plugins import sources

    came_from = sources()
    out = []
    for key in adapters.registered():
        version, auth = profile_of(key), auth_of(key)
        found = rows.get((key, version, auth))
        simulated = adapters.is_simulated(key)
        out.append({"connector_key": key, "profile_version": version, "auth_scheme": auth,
                    "simulated": simulated,
                    "source": came_from.get(key, "built_in"),
                    "cancels": adapters.can_cancel(key),
                    # Certified before, but not what it is now: why it must be done again.
                    "changed": found is None and any(k == key for k, _, _ in rows),
                    "certification": cert_dict(found) if found else None,
                    # T-48: what a change since the last live version means, before enrolling
                    "change": None if simulated or found else compatibility(key)})
    return out


def _certifications(key: str) -> list[tuple[str, str, str, str]]:
    """(profile, how it signs in, stage, who put it live) of every certification of this
    connector. Read in the platform's space; safe inside a customer's transaction (its binding
    is put back after)."""
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        return []
    with tenant_transaction(trust.context_for(platform["public_id"])):
        return list(ConnectorCertification.objects.filter(connector_key=key, **_scope())
                    .values_list("profile_version", "auth_scheme", "stage", "live_by_ref"))


def is_live(key: str, *, region: str | None = None, use_case: str | None = None) -> bool:
    """May a clinic use this partner now? The pretend partner always; a real one only when the
    version it speaks today is LIVE and, when asked about a country or a use case, its
    certification covers that one (T-44, DEV-611): a partner certified for lab orders in GB is not
    live for bookings, nor in another country. An unknown country is never covered. Read in the
    platform's space; safe inside a customer's transaction (the customer's binding is put back
    after)."""
    if adapters.is_simulated(key):
        return True
    if adapters.get(key) is None:
        return False
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        return False
    with tenant_transaction(trust.context_for(platform["public_id"])):
        row = ConnectorCertification.objects.filter(
            **_this(key), stage=CertStage.LIVE, **_scope()).first()
    if row is None or not approvals.verified(row):   # T-47: a live row nobody signed is not live
        return False
    if region is not None and region not in (row.regions or []):
        return False
    return use_case is None or use_case in (row.use_cases or [])


def is_suspended(key: str) -> bool:
    """Has Zoiko suspended the version of this connector that runs here? Its operations are then
    not sent (GHE-08 AT34, GHE-13 T-55). Read in the platform's space, like is_live."""
    if adapters.is_simulated(key) or adapters.get(key) is None:
        return False
    now = (profile_of(key), auth_of(key))
    return any((p, a) == now and stage == CertStage.SUSPENDED
               for p, a, stage, _ in _certifications(key))


def changed_since_live(key: str) -> bool:
    """It was live, and now speaks a version or signs in a way that is not (GHE-13 T-48): nothing
    is sent to it until that is certified and put live."""
    if adapters.is_simulated(key) or adapters.get(key) is None:
        return False
    now, rows = (profile_of(key), auth_of(key)), _certifications(key)
    if any((p, a) == now and stage == CertStage.LIVE for p, a, stage, _ in rows):
        return False
    return any((p, a) != now and live_by for p, a, _, live_by in rows)


def contract_terms(key: str) -> dict[str, int | None]:
    """The speed terms of the contract for the version this partner speaks today (GHE-18 C-08,
    DEV-644): {max_response_ms, failures_to_open}, each None when the contract does not say (or
    for the pretend partner). Read in the platform's space, like is_live; a suspended version's
    terms do not count."""
    none: dict[str, int | None] = {"max_response_ms": None, "failures_to_open": None}
    if adapters.is_simulated(key) or adapters.get(key) is None:
        return none
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        return none
    with tenant_transaction(trust.context_for(platform["public_id"])):
        row = (ConnectorCertification.objects.filter(**_this(key), **_scope())
               .exclude(stage=CertStage.SUSPENDED).order_by("-created_at").first())
    if row is None:
        return none
    return {"max_response_ms": row.max_response_ms, "failures_to_open": row.failures_to_open}


# ------------------------------------------------------------------ applications (DEV-373)
_KEY = re.compile(r"^[a-z][a-z0-9_.-]{2,63}$")
_VERSION = re.compile(r"^[A-Za-z0-9._-]{1,32}$")


def application_dict(a: CertificationApplication, certs: dict[tuple[str, str], Any] | None = None
                     ) -> dict[str, Any]:
    cert = (certs or {}).get((a.connector_key, a.profile_version))
    return {"id": a.public_id, "connector_key": a.connector_key,
            "profile_version": a.profile_version, "note": a.note, "status": a.status,
            "applicant": a.applicant_name, "decision_note": a.decision_note,
            "created_at": a.created_at.isoformat(),
            # Once accepted, the certification's own stage: sandbox, certified, live, suspended.
            "stage": cert.stage if cert is not None else None,
            "known_here": a.connector_key in adapters.registered()}


def _certs() -> dict[tuple[str, str], Any]:
    return {(r.connector_key, r.profile_version): r
            for r in ConnectorCertification.objects.filter(**_scope())}


def apply(*, applicant_tenant_ref: str, applicant_name: str, actor_ref: str, connector_key: Any,
          profile_version: Any, note: Any = "") -> dict[str, Any]:
    """A partner's developer asks for their system to be certified. One open application per
    system and version. Call with the platform tenant bound."""
    if not isinstance(connector_key, str) or not _KEY.match(connector_key):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["connector_key"])
    if not isinstance(profile_version, str) or not _VERSION.match(profile_version):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["profile_version"])
    words = " ".join(note.split()) if isinstance(note, str) else ""
    if len(words) > 300:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    try:
        with transaction.atomic():
            row = CertificationApplication.objects.create(
                applicant_tenant_ref=applicant_tenant_ref, applicant_name=applicant_name[:200],
                applicant_actor_ref=actor_ref, connector_key=connector_key,
                profile_version=profile_version, note=words, **_scope())
    except IntegrityError:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None   # one is already waiting
    record(actor_ref=actor_ref, action="connector.application_submitted",
           object_type="certification_application", object_ref=row.public_id,
           outcome=AuditOutcome.ALLOWED)
    return application_dict(row)


def applications_of(applicant_tenant_ref: str) -> list[dict[str, Any]]:
    certs = _certs()
    rows = CertificationApplication.objects.filter(
        applicant_tenant_ref=applicant_tenant_ref, **_scope()).order_by("-created_at")[:50]
    return [application_dict(a, certs) for a in rows]


def all_applications() -> list[dict[str, Any]]:
    certs = _certs()
    rows = CertificationApplication.objects.filter(**_scope()).order_by("-created_at")[:200]
    return [application_dict(a, certs) for a in rows]


def decide_application(*, application_ref: str, accept: bool, note: Any, actor_public_id: str,
                       decision: policy.Decision, organization_ref: str | None) -> dict[str, Any]:
    """Zoiko support accepts (the system's current version starts in the sandbox, as if enrolled)
    or declines with a reason. Accepting needs the system's adapter installed here."""
    _check(decision, actor_public_id, "write:platform", organization_ref, frozenset({"R11"}))
    words = " ".join(note.split()) if isinstance(note, str) else ""
    if not accept and not _NOTE.match(words):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    with transaction.atomic():
        row = CertificationApplication.objects.select_for_update().filter(
            public_id=application_ref, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.status != ApplicationStatus.SUBMITTED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if accept:
            if row.connector_key not in adapters.registered() or adapters.is_simulated(
                    row.connector_key):
                raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["connector_key"])
            if not ConnectorCertification.objects.filter(
                    connector_key=row.connector_key, profile_version=profile_of(row.connector_key),
                    **_scope()).exists():
                enrol(key=row.connector_key, actor_public_id=actor_public_id, decision=decision,
                      organization_ref=organization_ref)
            row.profile_version = profile_of(row.connector_key)
        row.status = ApplicationStatus.ACCEPTED if accept else ApplicationStatus.DECLINED
        row.decided_by_ref, row.decision_note = actor_public_id, words
        row.entity_version += 1
        row.save()
        record(actor_ref=actor_public_id,
               action=f"connector.application_{'accepted' if accept else 'declined'}",
               object_type="certification_application", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
        return application_dict(row, _certs())

