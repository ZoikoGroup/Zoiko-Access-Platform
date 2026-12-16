"""Writing and checking the audit chain."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import QuerySet

from foundation import crypto
from foundation.cell_context import CellContext, require_context
from foundation.payloads import check_reference_payload
from foundation.request_context import get_audit_extra, get_origin, get_request_id
from foundation.timeutil import UTC, Clock, utc_now

from .models import GENESIS_HASH, AuditCheckpoint, AuditEvent, AuditOutcome

_NAME = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_ACTION = re.compile(r"^[a-z][a-z0-9_.]{0,99}$")


class AuditError(RuntimeError):
    """The audit log was used in a way that would break its guarantees."""


def _chain(ctx: CellContext) -> QuerySet[AuditEvent]:
    """This tenant's events. Filtered here as well as by row-level security: two fences."""
    return AuditEvent.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)


def compute_hash(event: AuditEvent) -> str:
    """SHA-256 over every meaningful field plus the previous hash, in a fixed layout."""
    body = {
        "cell_id": event.cell_id,
        "tenant_id": str(event.tenant_id),
        "chain_seq": event.chain_seq,
        "occurred_at": event.occurred_at.astimezone(UTC).isoformat(),
        "actor_ref": event.actor_ref,
        "action": event.action,
        "object_type": event.object_type,
        "object_ref": event.object_ref,
        "outcome": event.outcome,
        "reason_code": event.reason_code,
        "request_id": event.request_id,
        "details": event.details,
        "prev_hash": event.prev_hash,
    }
    if event.hash_version >= 2:               # version 1 rows keep the layout they were sealed with
        body.update({
            "hash_version": event.hash_version, "actor_kind": event.actor_kind,
            "purpose_code": event.purpose_code, "session_ref": event.session_ref,
            "source_service": event.source_service, "build_digest": event.build_digest,
            "policy_digest": event.policy_digest,
        })
    if event.hash_version >= 3:
        body.update({"origin": event.origin, "source_ref": event.source_ref})
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass(frozen=True)
class Entry:
    """One event to append; see `record` for what the fields mean."""

    actor_ref: str
    action: str
    object_type: str
    object_ref: str
    outcome: AuditOutcome
    reason_code: str = ""
    details: dict[str, Any] | None = None
    purpose_code: str = ""
    policy_digest: str = ""
    source_ref: str = ""


def record(
    *,
    actor_ref: str,
    action: str,
    object_type: str,
    object_ref: str,
    outcome: AuditOutcome,
    reason_code: str = "",
    details: dict[str, Any] | None = None,
    purpose_code: str = "",
    policy_digest: str = "",
    source_ref: str = "",
    clock: Clock | None = None,
) -> AuditEvent:
    """Append one event to the current tenant's chain. Call inside the business transaction.
    Who the signed-in person is (kind, session, stated purpose) comes from the request, and only
    for events that person caused; `purpose_code` and `policy_digest` are given by the policy
    engine for its own decisions. Where the call came from is taken from the request ("system"
    outside one); `source_ref` names the evidence the decision rested on (DEV-506)."""
    entry = Entry(actor_ref, action, object_type, object_ref, outcome, reason_code, details,
                  purpose_code, policy_digest, source_ref)
    return record_many([entry], clock=clock)[0]


def record_many(entries: list[Entry], *, clock: Clock | None = None) -> list[AuditEvent]:
    """Append several events, in order, as `record` would one by one: every event is its own link
    in the chain. The lock, the look at the newest event and the write each happen once."""
    if not connection.in_atomic_block:
        raise AuditError("record() must run inside the same transaction as the action")
    for entry in entries:
        for value in (entry.actor_ref, entry.object_type, entry.object_ref):
            if not _NAME.match(value):
                raise AuditError("actor, object type and object ref must be plain identifiers")
        if not _ACTION.match(entry.action):
            raise AuditError("action must look like 'booking.confirm'")
        if entry.reason_code and not _NAME.match(entry.reason_code):
            raise AuditError("reason code must be a plain identifier")
        if entry.source_ref and not _NAME.match(entry.source_ref):
            raise AuditError("source evidence must be a reference")
    if not entries:
        return []
    ctx = require_context()
    who = get_audit_extra()
    origin = get_origin()

    with transaction.atomic():
        # One writer per tenant at a time, or two events could claim the same position.
        # The lock is released automatically at commit or rollback.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                [f"audit:{ctx.cell_id}:{ctx.tenant_id}"],
            )
        last = _chain(ctx).order_by("-chain_seq").first()
        seq = 0 if last is None else last.chain_seq
        prev = GENESIS_HASH if last is None else last.event_hash
        events: list[AuditEvent] = []
        for entry in entries:
            # never label someone else's event
            mine = who if who.get("actor_ref") == entry.actor_ref else {}
            seq += 1
            event = AuditEvent(
                chain_seq=seq,
                occurred_at=utc_now(clock),
                actor_ref=entry.actor_ref,
                action=entry.action,
                object_type=entry.object_type,
                object_ref=entry.object_ref,
                outcome=entry.outcome,
                reason_code=entry.reason_code,
                request_id=get_request_id(),
                actor_kind=mine.get("actor_kind", ""),
                purpose_code=entry.purpose_code or mine.get("purpose_code", ""),
                session_ref=mine.get("session_ref", ""),
                source_service=str(settings.ZOIKO_SERVICE_NAME)[:32],
                build_digest=str(settings.ZOIKO_BUILD)[:64],
                policy_digest=entry.policy_digest,
                origin=origin,
                source_ref=entry.source_ref,
                hash_version=3,
                details=check_reference_payload(entry.details or {}),
                prev_hash=prev,
            )
            # Fill in cell/tenant first so the hash covers them, then seal the row.
            event.cell_id, event.tenant_id = ctx.cell_id, ctx.tenant_id
            event.event_hash = prev = compute_hash(event)
            events.append(event)
        # bulk_create does not call save(): cell and tenant were set above from the bound context.
        AuditEvent.objects.bulk_create(events)
        return events


@dataclass(frozen=True)
class ChainReport:
    ok: bool
    checked: int
    first_bad_seq: int | None = None
    problem: str = ""


def verify_chain(after_seq: int = 0, after_hash: str = GENESIS_HASH) -> ChainReport:
    """Re-compute every hash for the current tenant and report the first mismatch. With
    `after_seq`/`after_hash` (a proven point), only the events after it are checked."""
    ctx = require_context()
    expected_prev, expected_seq, checked = after_hash, after_seq + 1, 0
    rows = _chain(ctx).filter(chain_seq__gt=after_seq)
    for event in rows.order_by("chain_seq").iterator(chunk_size=500):
        checked += 1
        if event.chain_seq != expected_seq:
            return ChainReport(False, checked, expected_seq, "a row is missing")
        if event.prev_hash != expected_prev:
            return ChainReport(False, checked, event.chain_seq, "link to the previous row broken")
        if compute_hash(event) != event.event_hash:
            return ChainReport(False, checked, event.chain_seq, "row content was changed")
        expected_prev, expected_seq = event.event_hash, expected_seq + 1
    return ChainReport(True, checked)


# ------------------------------------------------------------------ checkpoints (DEV-414)
def _existing(ctx: CellContext) -> AuditCheckpoint | None:
    return AuditCheckpoint.objects.select_for_update().filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()


def _existing_unlocked(ctx: CellContext) -> AuditCheckpoint | None:
    return AuditCheckpoint.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()


def _checkpoint(ctx: CellContext) -> AuditCheckpoint:
    """This customer's checkpoint, locked. Two requests at once (the platform app asks for its
    overview twice as it opens) may both find none: the first creates it, the second, refused by
    the one-per-customer rule, simply uses that one."""
    found = _existing(ctx)
    if found is not None:
        return found
    try:
        with transaction.atomic():                 # a savepoint: a refusal undoes only this
            AuditCheckpoint.objects.create(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)
    except IntegrityError:
        pass                                       # another request made it first
    return AuditCheckpoint.objects.select_for_update().get(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)


def signature_of(tenant_id: object, seq: int, event_hash: str) -> str:
    """The signature of a proven point (TC64, DEV-623)."""
    return crypto.seal("audit", str(tenant_id), str(seq), event_hash)


def _signed(point: AuditCheckpoint, ctx: CellContext) -> bool:
    return crypto.seal_ok(point.signature, "audit", str(ctx.tenant_id), str(point.verified_seq),
                          point.verified_hash)


def _advance(point: AuditCheckpoint, ctx: CellContext, seq: int) -> None:
    """Move the proven point to event `seq`, which was just checked."""
    found = _chain(ctx).filter(chain_seq=seq).values_list("event_hash", flat=True).first()
    if found is not None:
        point.verified_seq, point.verified_hash = seq, found
        point.signature = signature_of(ctx.tenant_id, seq, found)
        point.save()


def verify_since_checkpoint() -> ChainReport:
    """The fast check every screen uses (decided 30 Nov 2026): the proven point is still exactly
    as it was, then every event after it; the new end becomes the proven point. A failed daily
    full check is reported as a failure until a full check passes again."""
    ctx = require_context()
    with transaction.atomic():
        point = _checkpoint(ctx)
        if not point.full_ok:
            return ChainReport(False, 0, point.full_bad_seq, "the daily full check failed")
        if point.verified_seq:
            if not _signed(point, ctx):
                return ChainReport(False, 0, point.verified_seq,
                                   "the proven point is not signed by us")
            row = _chain(ctx).filter(chain_seq=point.verified_seq).first()
            if row is None or row.event_hash != point.verified_hash or \
                    compute_hash(row) != row.event_hash:
                return ChainReport(False, 1, point.verified_seq, "a proven row was changed")
        report = verify_chain(point.verified_seq, point.verified_hash or GENESIS_HASH)
        if report.ok and report.checked:
            # Only as far as was actually checked: events written meanwhile wait for next time.
            _advance(point, ctx, point.verified_seq + report.checked)
        return report


def chain_length() -> int:
    """How many events this customer's chain holds (their numbers run 1, 2, 3, ...). The fast
    check counts only what it newly checked; screens show this total."""
    newest = _chain(require_context()).order_by("-chain_seq").values_list("chain_seq", flat=True)
    return int(newest.first() or 0)


def full_check(clock: Clock | None = None) -> ChainReport:
    """The whole chain of the current tenant, from the first event (the worker, daily). The result
    is kept on the checkpoint, and a pass moves the proven point to the end. A point we signed
    must still match the chain: a chain rewritten from the start fails here."""
    ctx = require_context()
    report = verify_chain()
    held = _existing_unlocked(ctx)
    if report.ok and held is not None and held.verified_seq:
        kept = (_chain(ctx).filter(chain_seq=held.verified_seq)
                .values_list("event_hash", flat=True).first())
        if not _signed(held, ctx) or kept != held.verified_hash:
            report = ChainReport(False, report.checked, held.verified_seq,
                                 "the signed point no longer matches")
    with transaction.atomic():
        point = _checkpoint(ctx)
        point.full_checked_at, point.full_ok = utc_now(clock), report.ok
        point.full_bad_seq = report.first_bad_seq
        if report.ok and report.checked:
            _advance(point, ctx, report.checked)
        point.save()
    return report


def audit_trusted() -> bool:
    """GHE-06 AT-36 (DEV-670): may this customer's audit trail be relied on? False while its last
    daily full check failed, until a full check passes again. Identity decisions are refused
    meanwhile (trust.require_trusted_audit)."""
    ctx = require_context()
    point = AuditCheckpoint.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    return point is None or point.full_ok


INTEGRITY_TITLE = "Audit trail failed its integrity check: {name}"


def full_check_all_tenants() -> int:
    """For the worker, once a day: every customer's whole chain. Returns how many failed. Each
    failure opens a platform security incident for that customer (one while it stays open), with
    the first event that does not match and never the events themselves (AT-36, DEV-670)."""
    from foundation.cell_context import tenant_transaction
    from modules.trust import api as trust

    failed = 0
    for tenant in trust.list_tenants():
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            report = full_check()
        if not report.ok:
            failed += 1
            trust.open_platform_incident(
                title=INTEGRITY_TITLE.format(name=tenant["name"])[:120],
                details=(f"The daily full check of this customer's audit trail failed at event "
                         f"{report.first_bad_seq} ({report.problem or 'chain mismatch'}). "
                         "Identity decisions (matches, merges, match exports, guardian "
                         "approvals) are refused until a full check passes again."),
                safety_impact=False, security=True)
    return failed


def recent_events(limit: int = 50) -> list[dict[str, Any]]:
    """Newest events of the current tenant, as plain dicts (for screens and reports)."""
    ctx = require_context()
    rows = _chain(ctx).order_by("-chain_seq")[: max(1, min(limit, 200))]
    return [
        {
            "seq": e.chain_seq, "at": e.occurred_at.isoformat(), "actor": e.actor_ref,
            "action": e.action, "object": f"{e.object_type}:{e.object_ref}",
            "outcome": e.outcome, "reason": e.reason_code, "hash": e.event_hash[:12],
            "prev": e.prev_hash[:12],
        }
        for e in rows
    ]


def count_recent(*, action: str, object_ref: str, since: dt.datetime) -> int:
    """How many times this action was recorded on this object since then, in the current tenant
    (for alerts that fire on repeats, e.g. forged partner signatures, DEV-502)."""
    return _chain(require_context()).filter(
        action=action, object_ref=object_ref, occurred_at__gte=since).count()


def activity_summary(since: dt.datetime) -> dict[str, Any]:
    """Aggregate facts about this tenant's audit log (no rows): chain check, last entry, and
    the number of denied sign-ins since `since`."""
    ctx = require_context()
    events = _chain(ctx)
    last = events.order_by("-chain_seq").values_list("occurred_at", flat=True).first()
    report = verify_since_checkpoint()                 # fast; the full check runs daily (DEV-414)
    point = AuditCheckpoint.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    return {
        "chain_ok": report.ok, "chain_checked": report.checked,
        "chain_full_checked_at": point.full_checked_at.isoformat()
        if point and point.full_checked_at else None,
        "chain_bad_seq": report.first_bad_seq,
        "last_event_at": last.isoformat() if last else None,
        "failed_logins": events.filter(
            action="auth.login", outcome=AuditOutcome.DENIED, occurred_at__gte=since).count(),
    }


# --- The full audit viewer (URL document: the audit section, DEV-445) ---------------------------
_ACTION_PREFIX = re.compile(r"^[a-z][a-z0-9_.]{0,99}$")
SEARCH_PAGE = 50


def _row(e: AuditEvent) -> dict[str, Any]:
    return {
        "seq": e.chain_seq, "at": e.occurred_at.isoformat(), "actor": e.actor_ref,
        "actor_kind": e.actor_kind, "action": e.action, "object_type": e.object_type,
        "object_ref": e.object_ref, "outcome": e.outcome, "reason": e.reason_code,
        "purpose": e.purpose_code,
    }


def search_events(
    *,
    actor: str = "",
    action: str = "",
    outcome: str = "",
    object_ref: str = "",
    since: dt.datetime | None = None,
    until: dt.datetime | None = None,
    before_seq: int | None = None,
    limit: int = SEARCH_PAGE,
) -> dict[str, Any]:
    """This tenant's events, newest first, filtered. `action` matches a whole name or a family
    ("staff." or "staff"). `next` is the sequence number to continue before, or None."""
    ctx = require_context()
    rows = _chain(ctx)
    if actor:
        if not _NAME.match(actor):
            raise ValueError("actor")
        rows = rows.filter(actor_ref=actor)
    if action:
        if not _ACTION_PREFIX.match(action):
            raise ValueError("action")
        family = action if action.endswith(".") else f"{action}."
        rows = rows.filter(action=action) | rows.filter(action__startswith=family)
    if outcome:
        if outcome not in AuditOutcome.values:
            raise ValueError("outcome")
        rows = rows.filter(outcome=outcome)
    if object_ref:
        if not _NAME.match(object_ref):
            raise ValueError("object")
        rows = rows.filter(object_ref=object_ref)
    if since is not None:
        rows = rows.filter(occurred_at__gte=since)
    if until is not None:
        rows = rows.filter(occurred_at__lt=until)
    if before_seq is not None:
        rows = rows.filter(chain_seq__lt=before_seq)
    size = max(1, min(limit, 200))
    page = list(rows.order_by("-chain_seq")[: size + 1])
    more = len(page) > size
    page = page[:size]
    return {"events": [_row(e) for e in page],
            "next": page[-1].chain_seq if more and page else None}


def action_families() -> list[str]:
    """The first part of every action name in this tenant's log ("auth", "staff", ...)."""
    ctx = require_context()
    names = _chain(ctx).values_list("action", flat=True).distinct()
    return sorted({n.split(".", 1)[0] for n in names})


def _origin(e: AuditEvent) -> str:
    """Where it came from, read from what was sealed with it: a signed-in person, the system
    itself, or something else (a partner's key, a sign-in that has no session yet)."""
    if e.actor_kind or e.session_ref:
        return "person"
    return "system" if e.actor_ref == "system" else "other"


def event_detail(seq: int) -> dict[str, Any] | None:
    """One event with everything stored on it, and whether its seal and its link to the event
    before it still hold (so a reader sees at once if this entry was changed)."""
    ctx = require_context()
    event = _chain(ctx).filter(chain_seq=seq).first()
    if event is None:
        return None
    before = _chain(ctx).filter(chain_seq=seq - 1).values_list("event_hash", flat=True).first()
    linked = event.prev_hash == (before if seq > 1 else GENESIS_HASH)
    return {
        **_row(event),
        "details": event.details, "request_id": event.request_id,
        "session": event.session_ref, "source_service": event.source_service,
        "origin": _origin(event),
        "policy_digest": event.policy_digest[:12], "hash": event.event_hash,
        "origin_address": event.origin, "source_ref": event.source_ref,   # DEV-506
        "prev": event.prev_hash, "sealed_ok": compute_hash(event) == event.event_hash,
        "linked_ok": linked,
    }
