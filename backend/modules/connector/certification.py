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

import hashlib
import re
from typing import Any

from django.db import IntegrityError, transaction

from foundation.cell_context import require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy

from . import adapters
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


# How Zoiko's own HTTP contract signs a call. An adapter that says nothing is taken to use it.
USUAL_AUTH = "hmac-sha256"


def auth_of(key: str) -> str:
    """How the adapter says it signs in to the partner (its `auth_method`)."""
    return str(getattr(adapters.get(key), "auth_method", "") or USUAL_AUTH)


def profile_of(key: str) -> str:
    """What is certified: the profile version the adapter speaks ("1" when it does not say), and,
    when it signs in some other way than usual, that way too. So a change of sign-in is a new
    profile that needs certifying (GHE-13 T-48, DEV-614)."""
    adapter = adapters.get(key)
    if adapter is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    version = str(getattr(adapter, "profile_version", "1"))
    auth = auth_of(key)
    if auth == USUAL_AUTH:
        return version[:32]
    tag = "+" + (auth if len(auth) <= 15 else hashlib.sha256(auth.encode()).hexdigest()[:12])
    return version[:32 - len(tag)] + tag


def cert_dict(row: ConnectorCertification) -> dict[str, Any]:
    return {"public_id": row.public_id, "connector_key": row.connector_key,
            "profile_version": row.profile_version, "stage": row.stage,
            "enrolled_by": row.enrolled_by_ref, "certified_by": row.certified_by_ref,
            "live_by": row.live_by_ref, "note": row.note, "created_at": row.created_at.isoformat()}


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
        connector_key=key, profile_version=profile_of(key), **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row


def enrol(*, key: str, actor_public_id: str, decision: policy.Decision,
          organization_ref: str | None) -> dict[str, Any]:
    """Start the adapter's current profile version in the sandbox (support only)."""
    _check(decision, actor_public_id, "write:platform", organization_ref, frozenset({"R11"}))
    if adapters.is_simulated(key):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["key"])   # needs no certificate
    version = profile_of(key)
    try:
        with transaction.atomic():
            row = ConnectorCertification(connector_key=key, profile_version=version,
                                         enrolled_by_ref=actor_public_id, **_scope())
            row.save()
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
        if actor_public_id == row.enrolled_by_ref:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        row.stage, row.certified_by_ref = CertStage.CERTIFIED, actor_public_id
        row.save(update_fields=["stage", "certified_by_ref", "updated_at"])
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
        if actor_public_id in (row.enrolled_by_ref, row.certified_by_ref):
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        row.stage, row.live_by_ref = CertStage.LIVE, actor_public_id
        row.save(update_fields=["stage", "live_by_ref", "updated_at"])
        _audit(actor_public_id, "live", row)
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
    rows = {(r.connector_key, r.profile_version): r
            for r in ConnectorCertification.objects.filter(**_scope())}
    from .plugins import sources

    came_from = sources()
    out = []
    for key in adapters.registered():
        version = profile_of(key)
        found = rows.get((key, version))
        out.append({"connector_key": key, "profile_version": version,
                    "simulated": adapters.is_simulated(key),
                    "source": came_from.get(key, "built_in"),
                    "auth_method": auth_of(key), "cancels": adapters.can_cancel(key),
                    # Certified before, but not what it is now: why it must be done again.
                    "changed": found is None and any(k == key for k, _ in rows),
                    "certification": cert_dict(found) if found else None})
    return out


def _certifications(key: str) -> list[tuple[str, str, str]]:
    """(profile, stage, who put it live) of every certification of this connector. Read in the
    platform's space; safe inside a customer's transaction (its binding is put back after)."""
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        return []
    with tenant_transaction(trust.context_for(platform["public_id"])):
        return list(ConnectorCertification.objects.filter(connector_key=key, **_scope())
                    .values_list("profile_version", "stage", "live_by_ref"))


def is_live(key: str) -> bool:
    """May a clinic use this partner now? The pretend partner always; a real one only when the
    profile it speaks today is LIVE."""
    if adapters.is_simulated(key):
        return True
    if adapters.get(key) is None:
        return False
    now = profile_of(key)
    return any(p == now and stage == CertStage.LIVE for p, stage, _ in _certifications(key))


def is_suspended(key: str) -> bool:
    """Has Zoiko suspended the profile of this connector that runs here? Its operations are then
    not sent (GHE-08 AT34, GHE-13 T-55)."""
    if adapters.is_simulated(key) or adapters.get(key) is None:
        return False
    now = profile_of(key)
    return any(p == now and stage == CertStage.SUSPENDED for p, stage, _ in _certifications(key))


def changed_since_live(key: str) -> bool:
    """It was live, and now speaks a version or signs in a way that is not (GHE-13 T-48): nothing
    is sent to it until that is certified and put live."""
    if adapters.is_simulated(key) or adapters.get(key) is None:
        return False
    now, rows = profile_of(key), _certifications(key)
    if any(p == now and stage == CertStage.LIVE for p, stage, _ in rows):
        return False
    return any(p != now and live_by for p, _, live_by in rows)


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

