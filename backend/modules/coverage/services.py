"""Recording and ending a patient's insurance coverage.

Writes need a policy RECEIPT for `write:coverage` for exactly this actor, organization and patient.
Reads are for callers that already passed `read:coverage` for each patient. The member id is never
returned in full: lists show only its last four characters, which is enough to recognise a card.
Audit entries say who added or ended a coverage, never what it contains.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from django.db import transaction

from foundation import pagination
from foundation.cell_context import require_context
from foundation.crypto import decrypt, encrypt
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.consent import api as consent
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy
from modules.trust import api as trust

from . import insurers
from .models import Coverage, CoverageStatus, CoverCheck, InsuranceSharing

WRITE_COVERAGE = "write:coverage"
INSURANCE_PURPOSE = "insurance_details"      # the patient's choice, kept by the consent module
MAX_ACTIVE_PER_PERSON = 5
CHECKS_PER_HOUR = 10               # per policy: do not hammer an insurer
CHECK_FRESH_HOURS = 24             # how long an answer is still worth showing as current
COVER_DISCLAIMER = (
    "This is what the insurer said at the time shown. It is not a promise that a claim will be "
    "paid."
)
_CATEGORY = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_MEMBER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 \-/]{2,39}$")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _audit(by: str, action: str, ref: str) -> None:
    record(
        actor_ref=by,
        action=action,
        object_type="coverage",
        object_ref=ref,
        outcome=AuditOutcome.ALLOWED,
    )


def _own(coverage_ref: str) -> Coverage:
    found = Coverage.objects.filter(public_id=coverage_ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


def _text(value: str, field: str, low: int, high: int) -> str:
    value = " ".join((value or "").split())
    if not low <= len(value) <= high or any(ord(ch) < 32 for ch in value):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])
    return value


def _date(value: str, field: str) -> dt.date | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        parsed = dt.date.fromisoformat(value)
    except ValueError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field]) from None
    if not dt.date(1990, 1, 1) <= parsed <= dt.date(2100, 12, 31):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])
    return parsed


def coverage_dict(c: Coverage, today: dt.date) -> dict[str, Any]:
    """Safe to show: the member id appears only as its last four characters."""
    expired = c.valid_until is not None and c.valid_until < today
    return {
        "public_id": c.public_id,
        "person_ref": c.person_ref,
        "insurer_name": c.insurer_name,
        "plan_name": c.plan_name,
        "member_last4": c.member_last4,
        "valid_from": c.valid_from.isoformat() if c.valid_from else None,
        "valid_until": c.valid_until.isoformat() if c.valid_until else None,
        "status": c.status,
        "in_force": c.status == CoverageStatus.ACTIVE and not expired,
        "created_at": c.created_at.isoformat(),
    }


def add_coverage(
    *,
    person_ref: str,
    insurer_name: str,
    plan_name: str,
    member_id: str,
    valid_from: str,
    valid_until: str,
    actor_public_id: str,
    decision: policy.Decision,
    organization_public_id: str | None = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    ctx = require_context()
    today = utc_now(clock).date()
    policy.check_receipt(
        decision,
        actor_public_id=actor_public_id,
        operation=WRITE_COVERAGE,
        organization_public_id=organization_public_id,
        subject_ref=person_ref,
    )
    if not trust.person_exists(person_ref):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    insurer = _text(insurer_name, "insurer", 2, 80)
    plan = _text(plan_name, "plan", 0, 80) if (plan_name or "").strip() else ""
    member = (member_id or "").strip()
    if not _MEMBER.match(member):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["member_id"])
    start, end = _date(valid_from, "valid_from"), _date(valid_until, "valid_until")
    if start and end and end < start:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["date_order"])   # not a bad date
    with transaction.atomic():
        active = Coverage.objects.filter(
            person_ref=person_ref, status=CoverageStatus.ACTIVE, **_scope()
        ).count()
        if active >= MAX_ACTIVE_PER_PERSON:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)  # end an old one first
        row = Coverage(
            person_ref=person_ref,
            insurer_name=insurer,
            plan_name=plan,
            member_last4=member[-4:],
            valid_from=start,
            valid_until=end,
            added_by_ref=actor_public_id,
            member_ref_enc="",
            **_scope(),
        )
        # The sealed value is bound to this very row, so it cannot be moved to another coverage.
        row.member_ref_enc = encrypt(
            member, tenant_id=ctx.tenant_id, context=f"coverage:{row.public_id}:member_ref"
        )
        row.save()
        _audit(actor_public_id, "coverage.add", row.public_id)
        return coverage_dict(row, today)


def end_coverage(
    *,
    coverage_ref: str,
    actor_public_id: str,
    decision: policy.Decision,
    organization_public_id: str | None = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    today = utc_now(clock).date()
    with transaction.atomic():
        row = _own(coverage_ref)
        policy.check_receipt(
            decision,
            actor_public_id=actor_public_id,
            operation=WRITE_COVERAGE,
            organization_public_id=organization_public_id,
            subject_ref=row.person_ref,
        )
        if row.status == CoverageStatus.ENDED:
            return coverage_dict(row, today)  # repeating is harmless
        row.status = CoverageStatus.ENDED
        row.ended_by_ref = actor_public_id
        row.entity_version += 1
        row.save(update_fields=["status", "ended_by_ref", "entity_version", "updated_at"])
        _audit(actor_public_id, "coverage.end", row.public_id)
        return coverage_dict(row, today)


def get_coverage(coverage_ref: str, *, clock: Clock | None = None) -> dict[str, Any]:
    return coverage_dict(_own(coverage_ref), utc_now(clock).date())


def list_coverage(
    person_refs: list[str], *, include_ended: bool = False, clock: Clock | None = None,
    page: pagination.PageRequest | None = None,
) -> list[dict[str, Any]]:
    """Newest first. The caller has already been allowed to read each of these patients."""
    if not person_refs:
        return []
    today = utc_now(clock).date()
    rows = Coverage.objects.filter(person_ref__in=person_refs, **_scope())
    if not include_ended:
        rows = rows.filter(status=CoverageStatus.ACTIVE)
    return [coverage_dict(c, today) for c in pagination.apply(rows, page)]


def _same_name(a: str, b: str) -> bool:
    def key(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", (s or "").lower())

    return bool(key(a)) and key(a) == key(b)


def claim_policy(
    *, person_ref: str, coverage_ref: str, payer_name: str, service_date: Any,
    member_id: str | None, clock: Clock | None = None,
) -> dict[str, str]:
    """A claim is tied to the patient's own policy (DEV-749). Returns {member_id, coverage_ref}.

    With a policy named, it must be this patient's, in force on the service date, with the same
    insurer as the payer, and the patient must have shared insurance details with staff; the member
    id then comes from the policy (a member id typed in as well must match it). With none named,
    the claim is refused when the patient has a policy in force with this payer (say which one), and
    otherwise the clinic's typed member id is accepted and the claim is marked as not checked
    against a policy on file. The reason is named in `fields`, like the authorization check."""
    try:
        day = dt.date.fromisoformat(service_date)
    except (TypeError, ValueError):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["service_date"]) from None
    today = utc_now(clock).date()
    mine = Coverage.objects.filter(person_ref=person_ref, status=CoverageStatus.ACTIVE, **_scope())

    def in_force(c: Coverage) -> bool:
        return ((c.valid_from is None or c.valid_from <= day)
                and (c.valid_until is None or day <= c.valid_until)
                and day <= today + dt.timedelta(1))

    if not coverage_ref:
        if any(_same_name(c.insurer_name, payer_name) and in_force(c) for c in mine):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["coverage"])
        return {"member_id": member_id or "", "coverage_ref": ""}
    row = mine.filter(public_id=coverage_ref).first()
    if row is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["coverage"])
    if not _same_name(row.insurer_name, payer_name):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["coverage_payer"])
    if not in_force(row):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["coverage_not_in_force"])
    if not shared_with_staff([person_ref]).get(person_ref):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["coverage_not_shared"])
    member = decrypt(row.member_ref_enc, tenant_id=require_context().tenant_id,
                     context=f"coverage:{row.public_id}:member_ref")
    if member_id and member_id.strip() != member:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["member_id"])
    return {"member_id": member, "coverage_ref": row.public_id}


def shared_with_staff(person_refs: list[str]) -> dict[str, bool]:
    """person ref -> whether this patient shares insurance details with clinic staff.
    A patient with no choice has NOT shared (the cautious default). A choice made through the
    consent register (which can carry an end date) wins; one recorded before it existed still
    counts."""
    if not person_refs:
        return {}
    rows = InsuranceSharing.objects.filter(person_ref__in=person_refs, **_scope())
    legacy = {r.person_ref: r.share_with_staff for r in rows}
    decided = consent.states(person_refs, INSURANCE_PURPOSE)
    return {p: decided.get(p, legacy.get(p, False)) for p in person_refs}


def set_sharing(
    *,
    person_ref: str,
    share: bool,
    actor_public_id: str,
    decision: policy.Decision,
    organization_public_id: str | None = None,
    days: Any = None,
) -> dict[str, Any]:
    """The patient (or someone acting for them) chooses whether staff may see the insurance details,
    for good or for a number of days. Needs the same receipt as recording insurance. Choosing the
    same thing again is harmless."""
    policy.check_receipt(
        decision,
        actor_public_id=actor_public_id,
        operation=WRITE_COVERAGE,
        organization_public_id=organization_public_id,
        subject_ref=person_ref,
    )
    if not trust.person_exists(person_ref):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with transaction.atomic():
        row, made = InsuranceSharing.objects.select_for_update().get_or_create(
            person_ref=person_ref,
            defaults={"share_with_staff": share, "changed_by_ref": actor_public_id},
            **_scope(),
        )
        changed = made or row.share_with_staff != share
        if not made and changed:
            row.share_with_staff, row.changed_by_ref = share, actor_public_id
            row.entity_version += 1
            row.save(
                update_fields=["share_with_staff", "changed_by_ref", "entity_version", "updated_at"]
            )
        if changed:
            _audit(
                actor_public_id, "coverage.share" if share else "coverage.unshare", row.public_id
            )
        done = consent.set_consent(
            person_ref=person_ref, purpose=INSURANCE_PURPOSE, grant=share,
            actor_ref=actor_public_id, days=days)
    return {"person": person_ref, "share_with_staff": share, "until": done["expires_at"]}


# ------------------------------------------------------------------ asking the insurer
def check_dict(c: CoverCheck, clock: Clock | None = None) -> dict[str, Any]:
    now = utc_now(clock)
    return {
        "id": c.public_id, "coverage_ref": c.coverage_ref, "category": c.category,
        "result": c.result, "reason": c.reason,
        "reason_text": insurers.REASONS.get(c.reason, ""),
        "checked_at": c.created_at.isoformat(),
        # Who answered (DEV-371): a payer's own plan records on Zoiko, an insurer's system, or
        # nobody (we could not ask).
        "answered_by": ("payer_plans" if c.adapter == insurers.ZOIKO_PAYER
                        else "insurer" if c.adapter else "nobody"),
        "plan": c.source_ref[5:] if c.source_ref.startswith("plan:") else None,
        "fresh": now - c.created_at <= dt.timedelta(hours=CHECK_FRESH_HOURS),
        "disclaimer": COVER_DISCLAIMER,
    }


def check_cover(
    *,
    coverage_ref: str,
    category: str = "",
    actor_public_id: str,
    decision: policy.Decision,
    organization_public_id: str | None = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Ask the policy's insurer whether it covers `category` today, and record the answer.

    The caller has checked that this login may see this patient's insurance (the patient, or clinic
    staff only while the patient shares it). Needs the same receipt as recording insurance. A policy
    that is ended is refused; one that has run out is answered "expired" without asking anyone; an
    insurer with no adapter, or one that does not answer, gives "unknown" with the reason, never a
    guess. At most ten checks an hour for one policy."""
    ctx = require_context()
    now = utc_now(clock)
    category = (category or "").strip()
    if category and not _CATEGORY.match(category):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["category"])
    with transaction.atomic():
        row = _own(coverage_ref)
        policy.check_receipt(
            decision, actor_public_id=actor_public_id, operation=WRITE_COVERAGE,
            organization_public_id=organization_public_id, subject_ref=row.person_ref)
        if row.status != CoverageStatus.ACTIVE:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)    # an ended policy is not asked about
        recent = CoverCheck.objects.filter(
            coverage_ref=row.public_id, created_at__gte=now - dt.timedelta(hours=1), **_scope())
        if recent.count() >= CHECKS_PER_HOUR:
            raise ZoikoError(ErrorCode.RATE_LIMITED)
        today = now.date()
        answer = insurers.Answer(insurers.UNKNOWN, "no_connection")
        adapter_name = ""
        not_started = row.valid_from is not None and today < row.valid_from
        ran_out = row.valid_until is not None and today > row.valid_until
        if not_started or ran_out:
            answer = insurers.Answer(insurers.NOT_ELIGIBLE, "expired")
        else:
            adapter = insurers.adapter_for(row.insurer_name)
            if adapter is not None:
                adapter_name = adapter.name
                member = decrypt(
                    row.member_ref_enc, tenant_id=ctx.tenant_id,
                    context=f"coverage:{row.public_id}:member_ref")
                try:
                    answer = adapter.check(member_id=member, category=category, on=today)
                except Exception:  # noqa: BLE001 - any failure of an outside insurer is "unknown"
                    answer = insurers.Answer(insurers.UNKNOWN, "unavailable")
                if answer.result not in insurers.RESULTS or answer.reason not in insurers.REASONS:
                    answer = insurers.Answer(insurers.UNKNOWN, "unclear")   # never trust the shape
        made = CoverCheck.objects.create(
            coverage_ref=row.public_id, person_ref=row.person_ref, requested_by_ref=actor_public_id,
            category=category, result=answer.result, reason=answer.reason, adapter=adapter_name,
            source_ref=answer.source_ref[:64], **_scope())
        _audit(actor_public_id, "coverage.check", made.public_id)
        return check_dict(made, clock)


def list_checks(
    coverage_ref: str, *, limit: int = 20, clock: Clock | None = None
) -> list[dict[str, Any]]:
    """The answers recorded for one policy, newest first. The caller has authorized the read."""
    rows = CoverCheck.objects.filter(coverage_ref=coverage_ref, **_scope())
    return [check_dict(c, clock) for c in rows.order_by("-created_at")[: max(1, min(limit, 50))]]
