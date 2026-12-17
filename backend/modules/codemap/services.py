"""Code mapping and its review queue. Every function runs with the PLATFORM tenant bound; the caller
(an API view) has checked who is asking (DEV-322)."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import IntegrityError, transaction

from foundation import fhir
from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .models import CodeMapping, MappingState, RejectReason, UnitRule

MAX_LIST = 200


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def _audit(actor: str, action: str, row: CodeMapping) -> None:
    record(
        actor_ref=actor,
        action=f"codemap.{action}",
        object_type="code_mapping",
        object_ref=row.public_id,
        outcome=AuditOutcome.ALLOWED,
    )


def mapping_dict(m: CodeMapping) -> dict[str, Any]:
    return {
        "id": m.public_id,
        "source_system": m.source_system,
        "source_code": m.source_code,
        "source_display": m.source_display,
        "target_code": m.target_code or None,
        "state": m.state,
        "seen_count": m.seen_count,
        "last_seen_at": m.last_seen_at.isoformat() if m.last_seen_at else None,
        "proposed_by": m.proposed_by_ref or None,
        "decided_by": m.decided_by_ref or None,
        "decided_at": m.decided_at.isoformat() if m.decided_at else None,
        "reject_reason": m.reject_reason or None,
    }


def note_seen(codings: list[dict[str, str]], clock: Clock | None = None) -> int:
    """Record every local (non SNOMED CT) code a partner sent, once each, counting repeats. Returns
    how many were new. The code is only listed: nothing is guessed and no message is changed."""
    now = utc_now(clock)
    new = 0
    for c in codings:
        system, code = c.get("system", ""), c.get("code", "")
        if system == fhir.SNOMED or not system or not code:
            continue
        system, code = system[:200], code[:64]
        with transaction.atomic():
            row = (
                CodeMapping.objects.select_for_update()
                .filter(source_system=system, source_code=code, **_scope())
                .first()
            )
            if row is None:
                try:
                    with transaction.atomic():
                        row = CodeMapping.objects.create(
                            source_system=system,
                            source_code=code,
                            source_display=(c.get("display") or "")[:200],
                            **_scope(),
                        )
                    new += 1
                except IntegrityError:  # someone else listed it a moment ago
                    row = CodeMapping.objects.select_for_update().get(
                        source_system=system, source_code=code, **_scope()
                    )
            row.seen_count += 1
            row.last_seen_at = now
            row.save(update_fields=["seen_count", "last_seen_at", "updated_at"])
    return new


def _row(mapping_ref: str) -> CodeMapping:
    row = CodeMapping.objects.select_for_update().filter(public_id=mapping_ref, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row


def propose(*, mapping_ref: str, target_code: Any, by: str) -> dict[str, Any]:
    """Regional support proposes the SNOMED CT concept a local code means."""
    if not isinstance(target_code, str) or not fhir.sctid_ok(target_code.strip()):
        raise _bad("target_code")
    with transaction.atomic():
        row = _row(mapping_ref)
        if row.state not in (MappingState.UNMAPPED, MappingState.REJECTED):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.target_code, row.state, row.proposed_by_ref = (
            target_code.strip(),
            MappingState.PROPOSED,
            by,
        )
        row.decided_by_ref, row.decided_at, row.reject_reason = "", None, ""
        row.entity_version += 1
        row.save()
        _audit(by, "proposed", row)
        return mapping_dict(row)


def approve(*, mapping_ref: str, by: str, clock: Clock | None = None) -> dict[str, Any]:
    """A DIFFERENT person, the clinical safety officer, approves a proposed match."""
    with transaction.atomic():
        row = _row(mapping_ref)
        if row.state != MappingState.PROPOSED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if row.proposed_by_ref == by:
            raise ZoikoError(ErrorCode.POLICY_DENIED)  # nobody approves their own proposal
        row.state, row.decided_by_ref, row.decided_at = MappingState.APPROVED, by, utc_now(clock)
        row.entity_version += 1
        row.save()
        _audit(by, "approved", row)
        return mapping_dict(row)


def reject(*, mapping_ref: str, reason: Any, by: str, clock: Clock | None = None) -> dict[str, Any]:
    """The clinical safety officer rejects a proposed match, or says a code has no equivalent."""
    if reason not in RejectReason.values:
        raise _bad("reason")
    with transaction.atomic():
        row = _row(mapping_ref)
        if row.state not in (MappingState.UNMAPPED, MappingState.PROPOSED):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if row.state == MappingState.PROPOSED and row.proposed_by_ref == by:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        row.state, row.reject_reason = MappingState.REJECTED, reason
        row.decided_by_ref, row.decided_at = by, utc_now(clock)
        row.entity_version += 1
        row.save()
        _audit(by, "rejected", row)
        return mapping_dict(row)


def lookup(system: str, code: str) -> str | None:
    """The approved SNOMED CT concept for a local code, or None. Never a guess."""
    row = CodeMapping.objects.filter(
        source_system=system, source_code=code, state=MappingState.APPROVED, **_scope()
    ).first()
    return row.target_code if row else None


def list_mappings(*, state: str | None = None) -> list[dict[str, Any]]:
    rows = CodeMapping.objects.filter(**_scope())
    if state:
        if state not in MappingState.values:
            raise _bad("state")
        rows = rows.filter(state=state)
    return [mapping_dict(r) for r in rows.order_by("-last_seen_at", "-created_at")[:MAX_LIST]]


def waiting_count() -> int:
    return CodeMapping.objects.filter(
        state__in=(MappingState.UNMAPPED, MappingState.PROPOSED), **_scope()
    ).count()


# ------------------------------------------------------------ units of measured values (DEV-622)
MAX_FACTOR = Decimal("1e9")


def _unit_text(value: Any, field: str, most: int) -> str:
    """A unit as written: 1 to `most` characters, no spaces or control characters (UCUM codes
    have none)."""
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= most:
        raise _bad(field)
    text = value.strip()
    if any(ord(ch) < 33 for ch in text):
        raise _bad(field)
    return text


def _factor(value: Any) -> Decimal:
    """A conversion factor: a positive, finite number, at most a billion."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise _bad("factor")
    try:
        found = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise _bad("factor") from None
    if not found.is_finite() or found <= 0 or found > MAX_FACTOR:
        raise _bad("factor")
    return found


def unit_dict(u: UnitRule) -> dict[str, Any]:
    return {
        "id": u.public_id,
        "concept_code": u.concept_code,
        "unit": u.unit,
        "target_unit": u.target_unit or None,
        "factor": str(u.factor.normalize()) if u.factor is not None else None,
        "state": u.state,
        "seen_count": u.seen_count,
        "last_seen_at": u.last_seen_at.isoformat() if u.last_seen_at else None,
        "proposed_by": u.proposed_by_ref or None,
        "decided_by": u.decided_by_ref or None,
        "decided_at": u.decided_at.isoformat() if u.decided_at else None,
        "reject_reason": u.reject_reason or None,
    }


def note_unit(concept_code: str, unit: str, clock: Clock | None = None) -> bool:
    """List a unit a lab sent for a test, once, counting repeats, for two-person review. Returns
    whether it was new. Nothing is converted and no message is changed."""
    if not fhir.sctid_ok(concept_code) or not unit:
        return False
    unit, new = unit[:40], False
    with transaction.atomic():
        row = (UnitRule.objects.select_for_update()
               .filter(concept_code=concept_code, unit=unit, **_scope()).first())
        if row is None:
            try:
                with transaction.atomic():
                    row = UnitRule.objects.create(concept_code=concept_code, unit=unit, **_scope())
                new = True
            except IntegrityError:  # someone else listed it a moment ago
                row = UnitRule.objects.select_for_update().get(
                    concept_code=concept_code, unit=unit, **_scope())
        row.seen_count += 1
        row.last_seen_at = utc_now(clock)
        row.save(update_fields=["seen_count", "last_seen_at", "updated_at"])
    return new


def _unit_row(rule_ref: str) -> UnitRule:
    row = UnitRule.objects.select_for_update().filter(public_id=rule_ref, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row


def _filed_in(concept_code: str, *, but: UnitRule | None = None) -> str:
    """The unit an approved rule already files this test in, or "" (none approved yet)."""
    rows = UnitRule.objects.filter(
        concept_code=concept_code, state=MappingState.APPROVED, **_scope())
    if but is not None:
        rows = rows.exclude(pk=but.pk)
    found = rows.values_list("target_unit", flat=True).first()
    return found or ""


def propose_unit(*, rule_ref: str, target_unit: Any, factor: Any, by: str) -> dict[str, Any]:
    """Regional support proposes the unit a test is filed in and the factor from the unit sent.
    The same unit is factor 1. A test is filed in one unit only: a proposal for another one than
    an approved rule already uses is refused."""
    target = _unit_text(target_unit, "target_unit", 20)
    found = _factor(factor)
    with transaction.atomic():
        row = _unit_row(rule_ref)
        if row.state not in (MappingState.UNMAPPED, MappingState.REJECTED):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if target == row.unit and found != 1:
            raise _bad("factor")                     # the same unit cannot change a value
        filed = _filed_in(row.concept_code, but=row)
        if filed and filed != target:
            raise _bad("target_unit")
        row.target_unit, row.factor, row.state = target, found, MappingState.PROPOSED
        row.proposed_by_ref = by
        row.decided_by_ref, row.decided_at, row.reject_reason = "", None, ""
        row.entity_version += 1
        row.save()
        _audit_unit(by, "unit_proposed", row)
        return unit_dict(row)


def approve_unit(*, rule_ref: str, by: str, clock: Clock | None = None) -> dict[str, Any]:
    """A DIFFERENT person, the clinical safety officer, approves a proposed unit rule."""
    with transaction.atomic():
        row = _unit_row(rule_ref)
        if row.state != MappingState.PROPOSED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if row.proposed_by_ref == by:
            raise ZoikoError(ErrorCode.POLICY_DENIED)  # nobody approves their own proposal
        filed = _filed_in(row.concept_code, but=row)
        if filed and filed != row.target_unit:
            raise _bad("target_unit")                # approved elsewhere since it was proposed
        row.state, row.decided_by_ref, row.decided_at = MappingState.APPROVED, by, utc_now(clock)
        row.entity_version += 1
        row.save()
        _audit_unit(by, "unit_approved", row)
        return unit_dict(row)


def reject_unit(*, rule_ref: str, reason: Any, by: str,
                clock: Clock | None = None) -> dict[str, Any]:
    """The clinical safety officer rejects a proposal, or says a unit cannot be converted
    ("no_equivalent"). Values in it stay held."""
    if reason not in RejectReason.values:
        raise _bad("reason")
    with transaction.atomic():
        row = _unit_row(rule_ref)
        if row.state not in (MappingState.UNMAPPED, MappingState.PROPOSED):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if row.state == MappingState.PROPOSED and row.proposed_by_ref == by:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        row.state, row.reject_reason = MappingState.REJECTED, reason
        row.decided_by_ref, row.decided_at = by, utc_now(clock)
        row.entity_version += 1
        row.save()
        _audit_unit(by, "unit_rejected", row)
        return unit_dict(row)


def _audit_unit(actor: str, action: str, row: UnitRule) -> None:
    record(actor_ref=actor, action=f"codemap.{action}", object_type="unit_rule",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)


def unit_rules(concept_code: str) -> dict[str, Any]:
    """What is approved for a test: {"target": the unit it is filed in or "", "factors": {unit
    sent: factor}}. Only approved rows count; never a proposal or a guess."""
    rows = UnitRule.objects.filter(
        concept_code=concept_code, state=MappingState.APPROVED, **_scope())
    target, factors = "", {}
    for r in rows:
        if r.factor is None or not r.target_unit:
            continue
        target = r.target_unit
        factors[r.unit] = r.factor
    return {"target": target, "factors": factors}


def list_units(*, state: str | None = None) -> list[dict[str, Any]]:
    rows = UnitRule.objects.filter(**_scope())
    if state:
        if state not in MappingState.values:
            raise _bad("state")
        rows = rows.filter(state=state)
    return [unit_dict(r) for r in rows.order_by("-last_seen_at", "-created_at")[:MAX_LIST]]
