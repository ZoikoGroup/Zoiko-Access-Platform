"""Intended-purpose statements: what each capability is FOR, approved before it can go live.

GHE-08 AT01 (unknown purpose blocks enabling, no default classification), AT05 (a regulated
capability needs a legal manufacturer record) and AT07 (the intended users are stated). TEMPORARY
rules (DEV-184): a support or safety officer may propose, only a safety officer who did not write it
may approve, and the classification list is ours, not the documents'.
"""
from __future__ import annotations

from typing import Any

from django.db import transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.api import AuditOutcome, record, search_events

from . import care_operators, conditions, manufacturers
from .models import Classification, IntendedPurpose, PurposeStatus


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(*fields: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=list(fields))


def _text(value: object, field: str, low: int, high: int) -> str:
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not low <= len(text) <= high or any(ord(ch) < 32 for ch in text):
        raise _bad(field)
    return text


# the roles that can be named as a capability's users (patients, carers, clinic and partner staff)
MAX_SPECIALTIES = 10
MAX_AGE = 120
USER_ROLES = ("R01", "R02", "R03", "R04", "R05", "R06", "R09", "R13")


def users_of(capability: str) -> frozenset[str]:
    """The roles the APPROVED statement limits this capability to (GHE-08 AT07). Empty: no limit.
    Needs a bound tenant."""
    row = IntendedPurpose.objects.filter(
        capability=capability, status=PurposeStatus.APPROVED, **_scope()).first()
    return frozenset(row.allowed_roles) if row else frozenset()


def specialties_of(capability: str) -> frozenset[str]:
    """The specialties the APPROVED statement requires of a doctor using this capability (GHE-08
    AT07, DEV-701), lower-cased. Empty: no limit. Needs a bound tenant."""
    row = IntendedPurpose.objects.filter(
        capability=capability, status=PurposeStatus.APPROVED, **_scope()).first()
    return frozenset(s.casefold() for s in row.allowed_specialties) if row else frozenset()


def age_limits_of(capability: str) -> tuple[int | None, int | None]:
    """The approved statement's lowest and highest patient age (GHE-08 AT07, DEV-702); (None,
    None) when it states no age limit. Needs a bound tenant."""
    row = IntendedPurpose.objects.filter(
        capability=capability, status=PurposeStatus.APPROVED, **_scope()).first()
    return (row.min_age, row.max_age) if row else (None, None)


def excluded_conditions_of(capability: str) -> frozenset[str]:
    """The condition codes the APPROVED statement says it is NOT approved for (GHE-08 AT07,
    DEV-786). Empty: none. Needs a bound tenant."""
    row = IntendedPurpose.objects.filter(
        capability=capability, status=PurposeStatus.APPROVED, **_scope()).first()
    return frozenset(row.excluded_conditions) if row else frozenset()


def _age(value: object, field: str) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_AGE:
        raise _bad(field)
    return value


def _specialties(value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_SPECIALTIES:
        raise _bad("allowed_specialties")
    clean: dict[str, str] = {}
    for v in value:
        name = _text(v, "allowed_specialties", 2, 60)
        clean.setdefault(name.casefold(), name)          # "Cardiology" and "cardiology" are one
    return sorted(clean.values(), key=str.casefold)


def purpose_dict(p: IntendedPurpose) -> dict[str, Any]:
    return {
        "public_id": p.public_id, "capability": p.capability, "version": p.version,
        "statement": p.statement, "classification": p.classification,
        "intended_users": p.intended_users, "legal_manufacturer": p.legal_manufacturer,
        "allowed_roles": p.allowed_roles, "allowed_specialties": p.allowed_specialties,
        "min_age": p.min_age, "max_age": p.max_age,
        "excluded_conditions": p.excluded_conditions, "marketing_claim": p.marketing_claim,
        "care_operator_required": p.care_operator_required, "care_operator": p.care_operator,
        "status": p.status, "author_ref": p.author_ref, "approved_by_ref": p.approved_by_ref,
        "reclassifies": p.reclassifies, "reviews": 1 if p.first_reviewer_ref else 0,
        "reviews_needed": 2 if p.reclassifies else 1,
        "note": p.note, "rto_minutes": p.rto_minutes, "created_at": p.created_at.isoformat(),
    }


_TRAIL = {"safety.purpose_proposed": "proposed", "safety.purpose_first_review": "first_review",
          "safety.purpose_approved": "approved", "safety.purpose_retired": "retired"}


def claim_history(capability: str) -> list[dict[str, Any]]:
    """Every version of one capability's statement, oldest first, with its marketing claim, whether
    that claim differs from the version before it, and who proposed, reviewed and approved it and
    when, from the audit trail (GHE-08 AT02, DEV-732). Read-only."""
    rows = list(IntendedPurpose.objects.filter(
        capability=capability, **_scope()).order_by("version"))
    out: list[dict[str, Any]] = []
    before = ""
    for row in rows:
        events = search_events(object_ref=row.public_id, limit=50)["events"]
        trail = sorted(
            ({"what": _TRAIL[e["action"]], "at": e["at"], "by": e["actor"]}
             for e in events if e["action"] in _TRAIL), key=lambda e: e["at"])
        out.append({
            "public_id": row.public_id, "version": row.version, "status": row.status,
            "marketing_claim": row.marketing_claim, "changed": row.marketing_claim != before,
            "reclassifies": row.reclassifies, "trail": trail})
        before = row.marketing_claim
    return out


def list_purposes() -> list[dict[str, Any]]:
    rows = IntendedPurpose.objects.filter(**_scope()).order_by("capability", "-version")
    return [purpose_dict(r) for r in rows]


def propose(
    *, capability: str, statement: object, classification: object, intended_users: object,
    legal_manufacturer: object, actor_ref: str, rto_minutes: object = None,
    allowed_roles: object = None, allowed_specialties: object = None,
    min_age: object = None, max_age: object = None,
    care_operator_required: object = False, care_operator: object = "",
    marketing_claim: object = "", excluded_conditions: object = None,
) -> dict[str, Any]:
    """A new version of the statement for one capability, as a proposal. The caller has checked
    that `capability` is a real one."""
    clean = _text(statement, "statement", 20, 500)
    if classification not in Classification.values:
        raise _bad("classification")
    users = _text(intended_users, "intended_users", 3, 200)
    roles = [] if allowed_roles is None else allowed_roles
    if not isinstance(roles, list) or not all(r in USER_ROLES for r in roles):
        raise _bad("allowed_roles")
    specialties = _specialties(allowed_specialties)
    excluded = conditions.clean_codes(excluded_conditions)
    lowest, highest = _age(min_age, "min_age"), _age(max_age, "max_age")
    if lowest is not None and highest is not None and lowest > highest:
        raise _bad("max_age")
    maker = " ".join(legal_manufacturer.split()) if isinstance(legal_manufacturer, str) else ""
    if len(maker) > 120 or any(ord(ch) < 32 for ch in maker):
        raise _bad("legal_manufacturer")
    if not isinstance(care_operator_required, bool):
        raise _bad("care_operator_required")
    operator = " ".join(care_operator.split()) if isinstance(care_operator, str) else ""
    if len(operator) > 120 or any(ord(ch) < 32 for ch in operator) or (
            care_operator_required and not operator):
        raise _bad("care_operator")              # AT06: a statement that needs one must name it
    if not care_operator_required:
        operator = ""                            # a name left over after unticking is dropped
    claim = ""
    if marketing_claim not in (None, ""):
        claim = _text(marketing_claim, "marketing_claim", 5, 300)
    if rto_minutes is not None and (isinstance(rto_minutes, bool) or not isinstance(
            rto_minutes, int) or not 1 <= rto_minutes <= MAX_RTO_MINUTES):
        raise _bad("rto_minutes")
    with transaction.atomic():
        newest = IntendedPurpose.objects.filter(capability=capability, **_scope()).order_by(
            "-version").first()
        approved = IntendedPurpose.objects.filter(
            capability=capability, status=PurposeStatus.APPROVED, **_scope()).first()
        row = IntendedPurpose.objects.create(
            capability=capability, version=(newest.version + 1) if newest else 1,
            statement=clean, classification=classification, intended_users=users,
            legal_manufacturer=maker, author_ref=actor_ref, rto_minutes=rto_minutes,
            allowed_roles=sorted(set(roles)), allowed_specialties=specialties,
            min_age=lowest, max_age=highest, excluded_conditions=excluded,
            care_operator_required=care_operator_required, care_operator=operator,
            marketing_claim=claim,
            reclassifies=approved is not None and (
                approved.classification != classification or approved.marketing_claim != claim),
            **_scope())
        record(actor_ref=actor_ref, action="safety.purpose_proposed", object_type="purpose",
               object_ref=row.public_id, outcome=AuditOutcome.ALLOWED,
               details={"capability": capability, "version": row.version})
        return purpose_dict(row)


def _own(ref: str) -> IntendedPurpose:
    found = IntendedPurpose.objects.select_for_update().filter(public_id=ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


def approve(ref: str, *, actor_ref: str) -> dict[str, Any]:
    """Approve a proposal: not by its author, and a regulated one needs a named legal
    manufacturer. The previously approved version of the capability becomes superseded."""
    with transaction.atomic():
        row = _own(ref)
        if row.status != PurposeStatus.DRAFT:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if actor_ref == row.author_ref:
            raise ZoikoError(ErrorCode.POLICY_DENIED)            # nobody approves their own text
        if row.classification == Classification.REGULATED and not manufacturers.is_registered(
                row.legal_manufacturer):
            raise _bad("legal_manufacturer")                      # AT05: a checked name
        if row.care_operator_required and not care_operators.is_registered(row.care_operator):
            raise _bad("care_operator")                           # AT06: a checked name
        if row.reclassifies:                                      # AT02: two different reviewers
            if not row.first_reviewer_ref:
                row.first_reviewer_ref = actor_ref
                row.entity_version += 1
                row.save(update_fields=["first_reviewer_ref", "entity_version", "updated_at"])
                record(actor_ref=actor_ref, action="safety.purpose_first_review",
                       object_type="purpose", object_ref=row.public_id,
                       outcome=AuditOutcome.ALLOWED, details={"capability": row.capability})
                return purpose_dict(row)                          # still a proposal
            if actor_ref == row.first_reviewer_ref:
                raise ZoikoError(ErrorCode.POLICY_DENIED)         # a second, different person
        for older in IntendedPurpose.objects.select_for_update().filter(
                capability=row.capability, status=PurposeStatus.APPROVED, **_scope()):
            older.status = PurposeStatus.SUPERSEDED
            older.entity_version += 1
            older.save(update_fields=["status", "entity_version", "updated_at"])
        row.status, row.approved_by_ref = PurposeStatus.APPROVED, actor_ref
        row.entity_version += 1
        row.save(update_fields=["status", "approved_by_ref", "entity_version", "updated_at"])
        record(actor_ref=actor_ref, action="safety.purpose_approved", object_type="purpose",
               object_ref=row.public_id, outcome=AuditOutcome.ALLOWED,
               details={"capability": row.capability, "version": row.version})
        return purpose_dict(row)


def retire(ref: str, *, actor_ref: str, reason: object) -> dict[str, Any]:
    """Withdraw an approved or proposed statement, with a reason. A capability with no approved
    statement cannot go live."""
    note = _text(reason, "reason", 3, 300)
    with transaction.atomic():
        row = _own(ref)
        if row.status not in (PurposeStatus.DRAFT, PurposeStatus.APPROVED):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.status, row.note = PurposeStatus.RETIRED, note
        row.entity_version += 1
        row.save(update_fields=["status", "note", "entity_version", "updated_at"])
        record(actor_ref=actor_ref, action="safety.purpose_retired", object_type="purpose",
               object_ref=row.public_id, outcome=AuditOutcome.ALLOWED,
               details={"capability": row.capability})
        return purpose_dict(row)


MAX_RTO_MINUTES = 7 * 24 * 60          # a week: longer is not a recovery objective
CLINICAL_PRIORITY = (Classification.CLINICAL_SUPPORT, Classification.REGULATED)


def missing_recovery_for(capabilities: list[str]) -> list[str]:
    """GHE-15 H-09 (DEV-471): which of these capabilities are clinical support or regulated in
    their approved statement but state no recovery-time objective (sorted). Needs a bound tenant.
    A capability with no approved statement at all is `missing_for`'s concern."""
    return sorted(IntendedPurpose.objects.filter(
        capability__in=capabilities, status=PurposeStatus.APPROVED,
        classification__in=CLINICAL_PRIORITY, rto_minutes__isnull=True, **_scope()
    ).values_list("capability", flat=True))


def retired_for(capabilities: list[str]) -> list[str]:
    """Which of these capabilities were taken away (GHE-08 AT35, DEV-491): an approved statement
    was retired and no newer one is approved. Sorted. Needs a bound tenant."""
    rows = IntendedPurpose.objects.filter(capability__in=capabilities, **_scope())
    withdrawn = set(rows.filter(status=PurposeStatus.RETIRED).exclude(approved_by_ref="")
                    .values_list("capability", flat=True))
    approved = set(rows.filter(status=PurposeStatus.APPROVED)
                   .values_list("capability", flat=True))
    return sorted(withdrawn - approved)


def missing_for(capabilities: list[str]) -> list[str]:
    """Which of these capabilities have no approved statement (sorted). Needs a bound tenant."""
    approved = set(IntendedPurpose.objects.filter(
        capability__in=capabilities, status=PurposeStatus.APPROVED, **_scope()
    ).values_list("capability", flat=True))
    return sorted(set(capabilities) - approved)
