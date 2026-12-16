"""The access decision point: may THIS actor do THIS operation, for THIS purpose, right now?

Rules of the engine
- Default is DENY. Any missing, unknown or unverifiable input ends in a denial.
- A role is only one input. Purpose, organization and (later) a verified relationship to the
  patient must also hold.
- Hard prohibitions are checked before anything else and cannot be unlocked by other roles' rules.
- Every decision, allowed or denied, is stored and audited in the same transaction.
- The caller's claims are never trusted: roles come from the trust module, never from the request.
"""
from __future__ import annotations

import datetime as dt
import functools
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from django.db import connection, models, transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncDate

from foundation.cell_context import require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.outbox import emit
from foundation.request_context import get_request_id
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome
from modules.evidence.api import Entry as AuditEntry
from modules.evidence.api import record_many as audit_many
from modules.trust import api as trust

from .models import AccessDecision
from .rules import (
    HARD_PROHIBITIONS,
    POLICY_DIGEST,
    POLICY_VERSION,
    PROXY_SCOPE_OF,
    PURPOSES,
    READ_ONLY_PURPOSES,
    RESOURCE_CLASSES,
    ROLE_PURPOSES,
    RULES,
    VERBS,
)

_OPERATION = re.compile(r"^([a-z]+):([a-z_]+)$")
_REF = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


class Reason(models.TextChoices):
    ALLOWED = "ALLOWED"
    ACTOR_UNKNOWN = "ACTOR_UNKNOWN"
    NO_ROLE = "NO_ROLE"
    UNKNOWN_OPERATION = "UNKNOWN_OPERATION"
    HARD_PROHIBITION = "HARD_PROHIBITION"
    ROLE_NOT_PERMITTED = "ROLE_NOT_PERMITTED"
    PURPOSE_NOT_ALLOWED = "PURPOSE_NOT_ALLOWED"
    ORG_REQUIRED = "ORG_REQUIRED"
    ORG_MISMATCH = "ORG_MISMATCH"
    RELATIONSHIP_UNVERIFIED = "RELATIONSHIP_UNVERIFIED"


# When several roles each fail for a different reason, report the one closest to success.
_CLOSEST_FIRST = (
    Reason.RELATIONSHIP_UNVERIFIED, Reason.ORG_MISMATCH, Reason.ORG_REQUIRED,
    Reason.PURPOSE_NOT_ALLOWED, Reason.ROLE_NOT_PERMITTED, Reason.HARD_PROHIBITION,
)


class RelationshipChecker(Protocol):
    """Answers "is this relationship to the patient verified?". The real one reads the
    care-relationship and delegation tables (modules/trust/people.py and family.py)."""

    def verified(
        self, *, actor_public_id: str, condition: str, subject_ref: str, site: str = "",
        scope: str = "",
    ) -> bool: ...


class TrustRelationships:
    """The real checker: asks the trust module whether the link exists right now."""

    def verified(
        self, *, actor_public_id: str, condition: str, subject_ref: str, site: str = "",
        scope: str = "",
    ) -> bool:
        return trust.relationship_verified(
            actor_public_id=actor_public_id, condition=condition, subject_ref=subject_ref,
            site=site, scope=scope,
        )


class _PreparedRelationships:
    """TrustRelationships for a known list of patients: each kind of link is looked up once for
    all of them, then answered from that. Lives for one transaction only."""

    def __init__(self, subject_refs: list[str]) -> None:
        self._subjects = subject_refs
        self._found: dict[tuple[str, str, str, str], set[str]] = {}

    def verified(
        self, *, actor_public_id: str, condition: str, subject_ref: str, site: str = "",
        scope: str = "",
    ) -> bool:
        key = (actor_public_id, condition, site, scope)
        if key not in self._found:
            self._found[key] = trust.relationships_verified(
                actor_public_id=actor_public_id, condition=condition,
                subject_refs=self._subjects, site=site, scope=scope)
        return subject_ref in self._found[key]


class NoRelationships:
    """Verifies nothing, so every patient-linked door stays shut. Useful in tests."""

    def verified(
        self, *, actor_public_id: str, condition: str, subject_ref: str, site: str = "",
        scope: str = "",
    ) -> bool:
        return False


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: Reason
    decision_public_id: str
    role_code: str = ""

    def require(self) -> None:
        """Raise unless allowed. Use at the start of any protected operation."""
        if self.allowed:
            return
        if self.reason == Reason.RELATIONSHIP_UNVERIFIED:
            raise ZoikoError(ErrorCode.SUBJECT_LINK_UNVERIFIED)
        raise ZoikoError(ErrorCode.POLICY_DENIED)


def _judge_role(
    role: str, org_held: str, verb: str, cls: str, purpose: str, org_asked: str | None,
    subject: str | None, actor: str, checker: RelationshipChecker,
) -> Reason:
    if cls in HARD_PROHIBITIONS.get(role, frozenset()):
        return Reason.HARD_PROHIBITION
    verbs, condition = RULES.get(role, {}).get(cls, (frozenset(), ""))
    if verb not in verbs:
        return Reason.ROLE_NOT_PERMITTED
    if purpose not in ROLE_PURPOSES.get(role, frozenset()):
        return Reason.PURPOSE_NOT_ALLOWED
    if purpose in READ_ONLY_PURPOSES and verb != "read":
        return Reason.PURPOSE_NOT_ALLOWED
    if condition == "ORG":
        if org_asked is None:
            return Reason.ORG_REQUIRED
        if org_asked != org_held:
            return Reason.ORG_MISMATCH
        # Staff may deal only with patients connected to their own site (DEV-107).
        if subject is not None and not checker.verified(
            actor_public_id=actor, condition="SITE", subject_ref=subject, site=org_held
        ):
            return Reason.RELATIONSHIP_UNVERIFIED
    elif condition in ("OWN", "REL", "PROXY") and not (
        subject is not None
        and checker.verified(
            actor_public_id=actor, condition=condition, subject_ref=subject,
            scope=PROXY_SCOPE_OF.get(cls, "") if condition == "PROXY" else "")
    ):
        return Reason.RELATIONSHIP_UNVERIFIED
    return Reason.ALLOWED


def _roles_of(actor: str) -> list[tuple[str, str]] | None:
    """The roles in force now, or None if there is no such login."""
    try:
        return trust.active_roles(actor)
    except ZoikoError:
        return None


def _evaluate(
    actor: str, operation: str, purpose: str, org_asked: str | None, subject: str | None,
    checker: RelationshipChecker, roles_of: Callable[[str], list[tuple[str, str]] | None],
) -> tuple[Reason, str]:
    match = _OPERATION.match(operation)
    if not match or match[1] not in VERBS or match[2] not in RESOURCE_CLASSES:
        return Reason.UNKNOWN_OPERATION, ""
    if purpose not in PURPOSES:
        return Reason.PURPOSE_NOT_ALLOWED, ""
    verb, cls = match[1], match[2]
    held = roles_of(actor)
    if held is None:
        return Reason.ACTOR_UNKNOWN, ""
    if not held:
        return Reason.NO_ROLE, ""
    failures: set[Reason] = set()
    for role, org_held in held:
        reason = _judge_role(
            role, org_held, verb, cls, purpose, org_asked, subject, actor, checker
        )
        if reason == Reason.ALLOWED:
            return Reason.ALLOWED, role
        failures.add(reason)
    for reason in _CLOSEST_FIRST:
        if reason in failures:
            return reason, ""
    return Reason.ROLE_NOT_PERMITTED, ""


def decide(
    *,
    actor_public_id: str,
    operation: str,
    purpose_code: str,
    organization_public_id: str | None = None,
    subject_ref: str | None = None,
    relationships: RelationshipChecker | None = None,
) -> Decision:
    """Decide, store the decision and audit it. Needs a bound tenant (see cell_context)."""
    return decide_each(
        actor_public_id=actor_public_id, operation=operation, purpose_code=purpose_code,
        organization_public_id=organization_public_id, subject_refs=[subject_ref],
        relationships=relationships)[0]


def decide_each(
    *,
    actor_public_id: str,
    operation: str,
    purpose_code: str,
    organization_public_id: str | None = None,
    subject_refs: list[str | None],
    relationships: RelationshipChecker | None = None,
) -> list[Decision]:
    """`decide` once for each patient, in order. Every patient still gets their own decision row
    and their own audit event; the roles and links are only looked up once, and the rows are
    written together. Needs a bound tenant."""
    actor_ok = bool(_REF.match(actor_public_id))
    actor = actor_public_id if actor_ok else "unknown"
    org = organization_public_id if organization_public_id and _REF.match(
        organization_public_id) else None
    subjects = [s if s and _REF.match(s) else None for s in subject_refs]
    checker = relationships or _PreparedRelationships([s for s in subjects if s])
    roles_of = functools.cache(_roles_of)             # this call only: never kept between requests
    ctx = require_context()
    with transaction.atomic():
        rows: list[AccessDecision] = []
        for subject in subjects:
            if not actor_ok:
                reason, role = Reason.ACTOR_UNKNOWN, ""
            else:
                reason, role = _evaluate(
                    actor, operation, purpose_code, org, subject, checker, roles_of)
            rows.append(AccessDecision(
                cell_id=ctx.cell_id,                  # bulk_create does not call save()
                tenant_id=ctx.tenant_id,
                actor_ref=actor,
                operation=operation[:64],
                purpose_code=purpose_code[:32],
                organization_ref=org or "",
                subject_ref=subject or "",
                allowed=reason == Reason.ALLOWED,
                reason_code=reason.value,
                role_code=role,
                policy_version=POLICY_VERSION,
                request_id=get_request_id(),
            ))
        AccessDecision.objects.bulk_create(rows)
        audit_many([
            AuditEntry(
                actor_ref=actor,
                action="access.decide",
                object_type="access_decision",
                object_ref=row.public_id,
                outcome=AuditOutcome.ALLOWED if row.allowed else AuditOutcome.DENIED,
                reason_code=row.reason_code,
                details={"scope": row.operation},        # what was asked for (GHE-13 T-49)
                purpose_code=purpose_code[:32] if purpose_code in PURPOSES else "",
                policy_digest=POLICY_DIGEST,
            )
            for row in rows
        ])
    return [Decision(r.allowed, Reason(r.reason_code), r.public_id, r.role_code) for r in rows]


def recent_decisions(limit: int = 50) -> list[dict[str, object]]:
    """Newest access decisions of the current tenant, as plain dicts."""
    ctx = require_context()
    rows = AccessDecision.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).order_by(
        "-created_at")[: max(1, min(limit, 200))]
    return [
        {
            "at": r.created_at.isoformat(), "actor": r.actor_ref, "operation": r.operation,
            "purpose": r.purpose_code, "organization": r.organization_ref,
            "subject": r.subject_ref, "allowed": r.allowed, "reason": r.reason_code,
            "role": r.role_code,
        }
        for r in rows
    ]


def denial_summary(
    days: int = 7, *, clock: Clock | None = None, top: int = 10
) -> dict[str, Any]:
    """Refused access checks of this tenant over the last `days` UTC days (today included): the
    people refused most often, and a count for every day (zero days too). Numbers only: no
    patient and no reason text. The caller has authorized `read:evidence`."""
    days = max(1, min(days, 31))
    ctx = require_context()
    today = utc_now(clock).date()
    first = today - dt.timedelta(days=days - 1)
    rows = AccessDecision.objects.filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
        created_at__gte=dt.datetime.combine(first, dt.time.min, dt.timezone.utc))
    by_day = {
        r["day"]: r for r in rows.annotate(day=TruncDate("created_at", tzinfo=dt.timezone.utc))
        .values("day").annotate(total=Count("id"), denied=Count("id", filter=Q(allowed=False)))
    }
    people = (
        rows.filter(allowed=False).values("actor_ref")
        .annotate(denied=Count("id")).order_by("-denied", "actor_ref")[: max(1, top)]
    )
    totals = {r["actor_ref"]: r["n"] for r in rows.values("actor_ref").annotate(n=Count("id"))}
    return {
        "days": days,
        "by_person": [{"actor": r["actor_ref"], "denied": r["denied"],
                       "total": totals.get(r["actor_ref"], r["denied"])} for r in people],
        "by_day": [
            {"day": (d := first + dt.timedelta(days=i)).isoformat(),
             "denied": by_day.get(d, {}).get("denied", 0),
             "total": by_day.get(d, {}).get("total", 0)}
            for i in range(days)
        ],
    }


def decisions_about(
    subject_refs: list[str], *, exclude_actors: list[str] | None = None, limit: int = 100
) -> list[dict[str, object]]:
    """Newest access decisions that were ABOUT these patients (allowed and refused), as plain dicts.
    Used to show a patient who looked at their information. The caller has authorized the read."""
    if not subject_refs:
        return []
    ctx = require_context()
    rows = AccessDecision.objects.filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, subject_ref__in=subject_refs)
    if exclude_actors:
        rows = rows.exclude(actor_ref__in=exclude_actors)
    return [
        {"at": r.created_at.isoformat(), "actor": r.actor_ref, "operation": r.operation,
         "purpose": r.purpose_code, "allowed": r.allowed, "role": r.role_code,
         "subject": r.subject_ref}
        for r in rows.order_by("-created_at")[: max(1, min(limit, 200))]
    ]


def allowed_among(
    *,
    actor_public_id: str,
    operation: str,
    purpose_code: str,
    subject_refs: list[str],
    organization_public_id: str | None = None,
) -> set[str]:
    """The quiet check that filters a list: which of these patients may this actor do this for?
    The same as `authorize(announce=False)` for each, in ONE committed transaction: every patient
    asked about, allowed or refused, gets a stored decision and an audit event."""
    if connection.in_atomic_block:
        raise RuntimeError("allowed_among() must run outside a transaction so a denial is recorded")
    ctx = require_context()
    if not subject_refs:
        return set()
    with tenant_transaction(ctx):
        decisions = decide_each(
            actor_public_id=actor_public_id, operation=operation, purpose_code=purpose_code,
            organization_public_id=organization_public_id, subject_refs=list(subject_refs))
    return {ref for ref, d in zip(subject_refs, decisions, strict=True) if d.allowed}


RECEIPT_MAX_AGE = dt.timedelta(minutes=2)


def authorize(
    *,
    actor_public_id: str,
    operation: str,
    purpose_code: str,
    organization_public_id: str | None = None,
    subject_ref: str | None = None,
    relationships: RelationshipChecker | None = None,
    announce: bool = True,
) -> Decision:
    """Decide in its OWN committed transaction, then raise if denied.

    A refusal the person actually hit is announced as `access.denied.v1` (GHE-06): the operation,
    the purpose and the reason, never who or about whom. `announce=False` is for the quiet checks
    that filter a list, where a "no" just means "leave that one out".

    Why separate: raising inside the caller's transaction would roll back the stored denial
    and its audit event. A denial must always leave a trace, so this must run outside a
    transaction, with a tenant bound (see cell_context.bind_context).
    """
    if connection.in_atomic_block:
        raise RuntimeError("authorize() must run outside a transaction so a denial is recorded")
    ctx = require_context()
    with tenant_transaction(ctx):
        decision = decide(
            actor_public_id=actor_public_id, operation=operation, purpose_code=purpose_code,
            organization_public_id=organization_public_id, subject_ref=subject_ref,
            relationships=relationships,
        )
        if announce and not decision.allowed:
            emit(event_type="access.denied.v1", aggregate_type="access_decision",
                 aggregate_ref=decision.decision_public_id,
                 payload={"operation": operation[:64], "purpose": purpose_code[:32],
                          "reason": decision.reason.value})
    decision.require()
    return decision


def check_receipt(
    decision: Decision,
    *,
    actor_public_id: str,
    operation: str,
    organization_public_id: str | None = None,
    subject_ref: str | None = None,
) -> None:
    """A domain function proves it was authorized: the stored decision must be an ALLOW for
    exactly this actor, operation, organization and patient, and recent. Else POLICY_DENIED."""
    ctx = require_context()
    row = AccessDecision.objects.filter(
        public_id=decision.decision_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id
    ).first()
    fresh = row is not None and utc_now() - row.created_at <= RECEIPT_MAX_AGE
    if (
        row is None
        or not fresh
        or not row.allowed
        or row.actor_ref != actor_public_id
        or row.operation != operation
        or row.organization_ref != (organization_public_id or "")
        or row.subject_ref != (subject_ref or "")
    ):
        raise ZoikoError(ErrorCode.POLICY_DENIED)


def decision_counts(since: dt.datetime) -> dict[str, int]:
    """How many access checks this tenant made since `since`, and how many were denied."""
    ctx = require_context()
    rows = AccessDecision.objects.filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, created_at__gte=since)
    return {"total": rows.count(), "denied": rows.filter(allowed=False).count()}
