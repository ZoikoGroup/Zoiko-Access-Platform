"""Asking a partner to do something, and staying honest about what became of it.

The life of an operation (architecture sections 5 and 9, GHE-13):

  request_operation()   ONE transaction: the operation row, its first history step, the audit
                        record and the outbox event. Nothing is sent to the partner here.
  send_due()            a worker claims due operations (FOR UPDATE SKIP LOCKED) and marks them
                        `sent` in one short transaction, calls the partner OUTSIDE any transaction,
                        then records the answer in another. A crash in between leaves `sent`, which
                        recover_stuck() turns into `unknown`.
  reconcile_due()       asks the partner what became of operations that were accepted but not
                        confirmed, or whose outcome is unknown.

Rules that hold throughout
- A technical receipt (`accepted`) is never an outcome. Only the partner's own `confirmed` counts,
  and only `confirmed` makes `is_source_confirmed()` true.
- A call that may have reached the partner is never simply sent again. We ask first.
- Failures keep only the exception CLASS, never its message (messages can hold personal data).
"""

from __future__ import annotations

import datetime as dt
import re
import time
from collections.abc import Callable
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Q

from foundation.cell_context import require_context, tenant_transaction
from foundation.chain import GENESIS, chain_digest, verify_chain
from foundation.errors import ErrorCode, ZoikoError
from foundation.idempotency import request_digest
from foundation.identifiers import contains_nhs_number
from foundation.outbox import backoff_seconds, emit
from foundation.payloads import PayloadError, check_reference_payload
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy

from . import adapters, certification, circuit
from .adapters import (
    AdapterTimeout,
    AdapterUnavailable,
    AdapterUnsupported,
    OperationView,
    Outcome,
    PartnerResult,
)
from .models import (
    FINAL_STATES,
    WORK_STATES,
    ExternalOperation,
    OperationEvent,
    OperationEventType,
    OperationState,
)

WRITE_PARTNER = "write:partner"
STUCK_AFTER = dt.timedelta(minutes=5)  # `sent` for longer than this means a worker died
POLL_BASE_SECONDS = 30.0
# What an operation's `last_code` says when a PERSON settled it. A partner can never produce it (see
# _settle), so it cannot be mistaken for the partner's own word.
MANUAL_RESOLUTION = "manual_resolution"
# What a person must say they did before settling an operation by hand (GHE-13 T-63, DEV-613).
# The reference is theirs (a ticket or call number): never a name or anything about a patient.
CHECKED_BY = ("phone", "email", "partner_portal", "partner_document")
_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ./#_-]{2,35}")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _settlement(op: ExternalOperation) -> dict[str, str] | None:
    """What the person who settled it by hand said they checked, from the history."""
    if op.last_code != MANUAL_RESOLUTION:
        return None
    row = OperationEvent.objects.filter(
        operation=op, event_type=OperationEventType.RESOLVED, **_scope()).order_by("-seq").first()
    parts = row.code.split(":", 2) if row else []
    return {"checked_by": parts[1], "reference": parts[2]} if len(parts) == 3 else None


def operation_dict(op: ExternalOperation) -> dict[str, Any]:
    return {
        "settled": _settlement(op),
        "retracts": str(op.request.get("retracts", "")),     # the operation this one takes back
        "public_id": op.public_id,
        "connector_key": op.connector_key,
        "operation_type": op.operation_type,
        "subject_ref": op.subject_ref,
        "organization_ref": op.organization_ref,
        "state": op.state,
        "attempts": op.attempts,
        "polls": op.polls,
        "partner_ref": op.partner_ref,
        "last_code": op.last_code,
        "last_error": op.last_error,
        "created_at": op.created_at.isoformat(),
        "sent_at": op.sent_at.isoformat() if op.sent_at else None,
        "finished_at": op.finished_at.isoformat() if op.finished_at else None,
        "source_confirmed": is_source_confirmed(op),
        "held": op.held_at is not None and op.state not in FINAL_STATES,   # T-55 (DEV-854)
        # T-63 (DEV-855): a person's settlement keeps how they checked and what was uncertain.
        "settled_by_person": op.last_code == MANUAL_RESOLUTION,
        "settled_from": op.settled_from or None,
        "resolution_note": op.resolution_note,
    }


def is_source_confirmed(op: ExternalOperation) -> bool:
    """True only when the PARTNER has confirmed the outcome. A receipt, a timeout that "probably
    worked" or a person's manual settlement never counts: the other modules must ask this, not
    look at the state themselves."""
    return op.state == OperationState.CONFIRMED and op.last_code != MANUAL_RESOLUTION


def _view(op: ExternalOperation) -> OperationView:
    return OperationView(
        operation_ref=op.public_id,
        operation_type=op.operation_type,
        subject_ref=op.subject_ref,
        idempotency_key=op.idempotency_key,
        partner_ref=op.partner_ref,
        request=dict(op.request),
    )


def _parts(row: OperationEvent) -> list[Any]:
    return [
        row.operation.public_id,
        row.event_type,
        row.state_after,
        row.actor_ref,
        row.code,
        row.occurred_at.isoformat(),
    ]


def _log(
    op: ExternalOperation,
    event_type: str,
    *,
    actor_ref: str = "system",
    code: str = "",
    now: dt.datetime,
) -> None:
    last = OperationEvent.objects.filter(operation=op, **_scope()).order_by("-seq").first()
    seq = last.seq + 1 if last else 1
    prev = last.record_digest if last else GENESIS
    digest = chain_digest(
        prev, seq, op.public_id, event_type, op.state, actor_ref, code, now.isoformat()
    )
    try:
        with transaction.atomic():
            OperationEvent.objects.create(
                operation=op,
                seq=seq,
                event_type=event_type,
                state_after=op.state,
                actor_ref=actor_ref,
                code=code,
                occurred_at=now,
                prev_digest=prev,
                record_digest=digest,
                **_scope(),
            )
    except IntegrityError:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None


# Written out in full so the event catalogue check (tests/test_event_catalog.py) can find them.
_EVENT_TYPES = {
    "accepted": "connector.operation.accepted.v1",
    "confirmed": "connector.operation.confirmed.v1",
    "rejected": "connector.operation.rejected.v1",
    "unknown": "connector.operation.unknown.v1",
    "dead": "connector.operation.dead.v1",
    "held": "connector.operation.held.v1",
    "cancelled": "connector.operation.cancelled.v1",
}


def _announce(op: ExternalOperation, kind: str) -> None:
    """Tell the rest of the product, by event. Payloads are references and the state only."""
    emit(
        event_type=_EVENT_TYPES[kind],
        aggregate_type="external_operation",
        aggregate_ref=op.public_id,
        payload={
            "operation_ref": op.public_id,
            "operation_type": op.operation_type,
            "subject_ref": op.subject_ref,
            "state": op.state,
        },
        dedupe_key=f"op:{op.public_id}:{kind}",
    )


def _settle(op: ExternalOperation, result: PartnerResult, now: dt.datetime) -> None:
    """Move an operation to where the partner's answer puts it. Call inside a transaction."""
    if result.partner_ref:
        op.partner_ref = result.partner_ref[:128]
    op.last_code = "" if result.code == MANUAL_RESOLUTION else result.code[:64]
    if result.outcome is Outcome.CONFIRMED:
        op.state, op.finished_at = OperationState.CONFIRMED, now
        _log(op, OperationEventType.CONFIRMED, now=now)
        _announce(op, "confirmed")
    elif result.outcome is Outcome.REJECTED:
        op.state, op.finished_at = OperationState.REJECTED, now
        _log(op, OperationEventType.REJECTED, code=result.code[:64], now=now)
        _announce(op, "rejected")
    elif op.state != OperationState.ACCEPTED:  # a receipt: wait for the real answer
        op.state = OperationState.ACCEPTED
        _log(op, OperationEventType.ACCEPTED, now=now)
        _announce(op, "accepted")
    if op.state == OperationState.ACCEPTED:
        op.next_attempt_at = now + dt.timedelta(seconds=POLL_BASE_SECONDS)


# --------------------------------------------------------------------------- asking


def request_operation(
    *,
    connector_key: str,
    operation_type: str,
    subject_ref: str,
    organization_ref: str,
    idempotency_key: str,
    request: dict[str, Any],
    requested_by_ref: str,
    decision: policy.Decision,
    max_attempts: int = 5,
    clock: Clock | None = None,
    authorized_as: str = WRITE_PARTNER,
    receipt_subject_ref: str | None = None,
    receipt_without_organization: bool = False,
) -> dict[str, Any]:
    """Queue an operation for a partner. The caller must hold a fresh policy receipt for this
    actor at this organization: normally for `write:partner`. A feature that asks a partner on
    behalf of something the person was already allowed to do (confirming a booking) passes that
    permission instead, with the patient it was checked for (`authorized_as`,
    `receipt_subject_ref`): the receipt must match all of it exactly. Asking again with the same
    key and the same request returns the same operation; the same key with a different request is
    refused."""
    # A patient's own agreement is authorized for the patient, not at an organisation (DEV-323): it
    # is still checked exactly, for this actor, operation and patient.
    policy.check_receipt(
        decision,
        actor_public_id=requested_by_ref,
        operation=authorized_as,
        organization_public_id=None if receipt_without_organization else organization_ref,
        subject_ref=receipt_subject_ref,
    )
    if adapters.get(connector_key) is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["connector"])
    if not 1 <= max_attempts <= 10:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["max_attempts"])
    if not 16 <= len(idempotency_key) <= 128:  # GHE-13: 16 to 128 characters
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["idempotency_key"])
    try:
        body = check_reference_payload(request)
    except PayloadError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["request"]) from None
    digest = request_digest([connector_key, operation_type, subject_ref, body])
    now = utc_now(clock)
    try:
        with transaction.atomic():
            op = ExternalOperation.objects.create(
                connector_key=connector_key,
                operation_type=operation_type,
                subject_ref=subject_ref,
                organization_ref=organization_ref,
                idempotency_key=idempotency_key,
                request=body,
                request_digest=digest,
                requested_by_ref=requested_by_ref,
                max_attempts=max_attempts,
                next_attempt_at=now,
                **_scope(),
            )
            _log(op, OperationEventType.REQUESTED, actor_ref=requested_by_ref, now=now)
            record(
                actor_ref=requested_by_ref,
                action="connector.request",
                object_type="external_operation",
                object_ref=op.public_id,
                outcome=AuditOutcome.ALLOWED,
            )
            return operation_dict(op)
    except IntegrityError:
        existing = ExternalOperation.objects.filter(
            connector_key=connector_key, idempotency_key=idempotency_key, **_scope()
        ).first()
        if existing is None or existing.request_digest != digest:
            raise ZoikoError(ErrorCode.DUPLICATE_COMMAND) from None
        return operation_dict(existing)  # the same request: same operation


# --------------------------------------------------------------------------- no longer wanted


def request_retraction(*, operation_ref: str, operation_type: str, clock: Clock | None = None
                       ) -> dict[str, Any]:
    """Ask the partner to take back something it was asked that is no longer wanted (GHE-12
    WF-T46, DEV-615). The one thing asked of a partner with no person asking, so it is allowed
    only for an operation already withdrawn, to the same partner, once."""
    now = utc_now(clock)
    with transaction.atomic():
        original = _locked(operation_ref)
        if original.withdrawn_at is None or original.operation_type == operation_type:
            raise ZoikoError(ErrorCode.UNSAFE_REPLAY)
        key = f"retract-{original.public_id}"
        existing = ExternalOperation.objects.filter(
            connector_key=original.connector_key, idempotency_key=key, **_scope()).first()
        if existing is not None:
            return operation_dict(existing)
        body = {**original.request, "retracts": original.public_id}
        op = ExternalOperation.objects.create(
            connector_key=original.connector_key, operation_type=operation_type,
            subject_ref=original.subject_ref, organization_ref=original.organization_ref,
            idempotency_key=key, request=body,
            request_digest=request_digest(
                [original.connector_key, operation_type, original.subject_ref, body]),
            requested_by_ref="system", partner_ref=original.partner_ref, next_attempt_at=now,
            **_scope())
        _log(op, OperationEventType.REQUESTED, now=now)
        record(actor_ref="system", action="connector.retract", object_type="external_operation",
               object_ref=op.public_id, outcome=AuditOutcome.ALLOWED)
        return operation_dict(op)


def _stop(op: ExternalOperation, now: dt.datetime) -> None:
    op.state, op.finished_at = OperationState.WITHDRAWN, now
    op.save(update_fields=["state", "finished_at", "updated_at"])
    _log(op, OperationEventType.WITHDRAWN, now=now)


def withdraw(*, subject_ref: str, operation_type: str, clock: Clock | None = None
             ) -> list[dict[str, str]]:
    """What was asked about this subject is no longer wanted (GHE-12 WF-T27). What has not gone
    never goes. Returns the operations the partner may already have, for a person to follow up;
    each is returned once, however often this is called."""
    now = utc_now(clock)
    may_hold: list[dict[str, str]] = []
    with transaction.atomic():
        for op in ExternalOperation.objects.select_for_update().filter(
                subject_ref=subject_ref, operation_type=operation_type,
                withdrawn_at__isnull=True, **_scope()
        ).exclude(state=OperationState.REJECTED):
            arrived = op.state in (OperationState.SENT, OperationState.ACCEPTED,
                                   OperationState.UNKNOWN, OperationState.CONFIRMED
                                   ) or _may_have_arrived(op)
            op.withdrawn_at = now
            op.save(update_fields=["withdrawn_at", "updated_at"])
            if op.state == OperationState.PENDING:
                _stop(op, now)
            if arrived:
                may_hold.append({"public_id": op.public_id, "connector_key": op.connector_key,
                                 "organization_ref": op.organization_ref})
    return may_hold


# --------------------------------------------------------------------------- sending


def _suspended(key: str) -> bool:
    """A real partner whose version in use was suspended after its operations were queued (new
    ones are already refused before they are queued: is_live)."""
    from .certification import is_suspended

    return is_suspended(key)


def _passable(
    ops: list[ExternalOperation], now: dt.datetime, limit: int
) -> list[ExternalOperation]:
    """Leave out operations whose connector's circuit is open or halted, and let only ONE through
    for a connector on trial (DEV-221). Also leave out those of a partner that has been suspended
    (GHE-08 AT34, DEV-482): a suspension stops what was already queued, not only new requests.
    Those left out simply stay as they are, held, nothing deleted."""
    chosen: list[ExternalOperation] = []
    seen: dict[str, tuple[bool, bool]] = {}
    trial_used: set[str] = set()
    for op in ops:
        key = op.connector_key
        if key not in seen:
            blocked, trial = circuit.blocked(key, now)
            seen[key] = (blocked or _suspended(key), trial)
        is_blocked, trial = seen[key]
        if is_blocked or (trial and key in trial_used):
            continue
        if trial:
            trial_used.add(key)
        chosen.append(op)
        if len(chosen) >= limit:
            break
    return chosen


class _Terms:
    """The contracts' speed terms for one worker pass, read once per partner (DEV-887)."""

    def __init__(self) -> None:
        self._seen: dict[str, dict[str, int | None]] = {}

    def of(self, key: str) -> dict[str, int | None]:
        if key not in self._seen:
            from .certification import contract_terms

            self._seen[key] = contract_terms(key)
        return self._seen[key]


def _timed(call: Any, operation: Any) -> tuple[Any, float]:
    """Make one call to a partner; return what it gave (or raised) and how long it took, in ms."""
    started = time.monotonic()
    try:
        got: Any = call(operation)
    except Exception as exc:  # noqa: BLE001 - the caller decides what each failure means
        got = exc
    return got, (time.monotonic() - started) * 1000


def _circuit_after(key: str, outcome: Any, now: dt.datetime, elapsed_ms: float = 0.0,
                   terms: _Terms | None = None) -> None:
    """Tell the circuit how the call went. A missing adapter is not the partner's failure. An
    answer slower than the contract allows (GHE-18 C-08, DEV-887) counts against the circuit like
    a failure, though the answer itself is used."""
    agreed = terms.of(key) if terms is not None else {"max_response_ms": None,
                                                      "failures_to_open": None}
    limit, threshold = agreed["max_response_ms"], agreed["failures_to_open"]
    if isinstance(outcome, PartnerResult):
        if limit is not None and elapsed_ms > limit:
            circuit.failed(key, now, "slow_response", threshold)
        else:
            circuit.succeeded(key)
    elif isinstance(outcome, AdapterUnsupported):
        circuit.halt(key, "unsupported")
    elif isinstance(outcome, Exception):
        circuit.failed(key, now, type(outcome).__name__, threshold)


def backlog() -> list[dict[str, Any]]:
    """GHE-18 C-02 (DEV-882): what is waiting for each partner, so a stalled one's backlog is
    seen: how many operations are still to be sent or still waiting for the partner's answer, and
    since when the oldest has waited. Held ones are not counted: they are already with the clinic
    as work to settle (DEV-854). Partners with nothing waiting are left out. Tenant bound."""
    from django.db.models import Count, Min

    rows = (ExternalOperation.objects.filter(state__in=WORK_STATES, held_at__isnull=True,
                                             withdrawn_at__isnull=True, **_scope())
            .values("connector_key").annotate(waiting=Count("id"), since=Min("created_at"))
            .order_by("connector_key"))
    return [{"connector_key": r["connector_key"], "waiting": r["waiting"],
             "waiting_since": r["since"].isoformat()} for r in rows]


def _due_per_connector(now: dt.datetime, limit: int) -> list[ExternalOperation]:
    """The due operations, taken partner by partner (GHE-18 C-02, DEV-882). A partner whose
    circuit is open or halted, or that is suspended, gives none; one on trial gives one; every
    other gives up to `limit`. So however much one stalled partner has queued, the others are
    still sent: its backlog waits, it does not fill the worker's pass. Oldest first overall."""
    pending = ExternalOperation.objects.filter(
        state=OperationState.PENDING, next_attempt_at__lte=now, withdrawn_at__isnull=True,
        **_scope())
    keys = sorted(set(pending.values_list("connector_key", flat=True)))
    found: list[ExternalOperation] = []
    for key in keys:
        is_blocked, trial = circuit.blocked(key, now)
        if is_blocked or _suspended(key):
            continue
        found.extend(pending.filter(connector_key=key).select_for_update(skip_locked=True)
                     .order_by("next_attempt_at")[: 1 if trial else limit])
    return sorted(found, key=lambda op: op.next_attempt_at)


SUSPENDED_CODE = "connector_suspended"
CHANGED_CODE = "connector_changed"      # T-48: it changed and is not certified as it is now

# GHE-08 AT34 (DEV-608): other modules say when a queued operation may no longer be sent (the
# connector does not know what a booking or a market is). A rule returns a code to stop it, or "".
_STOP_RULES: list[Callable[[str, str], str]] = []


def register_stop_rule(rule: Callable[[str, str], str]) -> None:
    """`rule(operation_type, connector_key)`, asked with the tenant bound."""
    if rule not in _STOP_RULES:
        _STOP_RULES.append(rule)


def _stopped_by_rule(operation_type: str, key: str) -> str:
    return next((code for rule in _STOP_RULES if (code := rule(operation_type, key))), "")


def _park_suspended(now: dt.datetime) -> None:
    """GHE-13 T-55 (DEV-602): nothing more is asked of a connector Zoiko has suspended. Each
    unfinished operation becomes "needs a person", which puts it on its clinic's work queue. The
    same for one that changed since it was put live (T-48, DEV-614)."""
    with tenant_transaction():
        unfinished = ExternalOperation.objects.filter(
            Q(state__in=[OperationState.ACCEPTED, OperationState.UNKNOWN])
            | Q(state=OperationState.PENDING, withdrawn_at__isnull=True), **_scope())
        keys = set(unfinished.values_list("connector_key", flat=True))
        stopped = {k: SUSPENDED_CODE for k in keys if certification.is_suspended(k)}
        stopped.update({k: CHANGED_CODE for k in keys - set(stopped)
                        if certification.changed_since_live(k)})
        if not stopped:
            return
        for op in unfinished.select_for_update(skip_locked=True).filter(
                connector_key__in=list(stopped)):
            code = stopped[op.connector_key]
            op.state, op.last_code = OperationState.DEAD, code
            op.save(update_fields=["state", "last_code", "updated_at"])
            _log(op, OperationEventType.DEAD, code=code, now=now)
            _announce(op, "dead")


def _park_stopped(now: dt.datetime) -> None:
    """Queued and not yet sent, but no longer allowed (AT34): it becomes "needs a person". Calls
    already sent are still asked about, so nothing is left unknown."""
    with tenant_transaction():
        waiting = ExternalOperation.objects.filter(
            state=OperationState.PENDING, withdrawn_at__isnull=True, **_scope())
        for operation_type, key in set(waiting.values_list("operation_type", "connector_key")):
            code = _stopped_by_rule(operation_type, key)
            if not code:
                continue
            for op in waiting.select_for_update(skip_locked=True).filter(
                    operation_type=operation_type, connector_key=key):
                op.state, op.last_code = OperationState.DEAD, code
                op.save(update_fields=["state", "last_code", "updated_at"])
                _log(op, OperationEventType.DEAD, code=code, now=now)
                _announce(op, "dead")


def _claim_due(now: dt.datetime, limit: int) -> list[ExternalOperation]:
    """Take operations that are due and mark them `sent`, in one short transaction. Several
    workers may run at once: a locked row is skipped, never taken twice. A connector whose
    circuit is open keeps its operations waiting here (DEV-221)."""
    with tenant_transaction():
        # Whatever brought one back to the queue (a failed try, "no record", a person), one that
        # is no longer wanted never goes (DEV-589).
        for op in ExternalOperation.objects.select_for_update(skip_locked=True).filter(
                state=OperationState.PENDING, withdrawn_at__isnull=False, **_scope()):
            _stop(op, now)
        due = _passable(_due_per_connector(now, limit), now, limit)
        for op in due:
            op.state = OperationState.SENT
            op.attempts += 1
            op.sent_at = now
            op.save(update_fields=["state", "attempts", "sent_at", "updated_at"])
            _log(op, OperationEventType.SENT, now=now)
    return due


def _record_outcome(op_ref: str, call: Any, now: dt.datetime) -> None:
    """Apply what happened on the call. `call` is a PartnerResult or the exception that came
    back. Runs in its own transaction, after the partner has been called."""
    with tenant_transaction():
        op = ExternalOperation.objects.select_for_update().get(public_id=op_ref, **_scope())
        if op.state != OperationState.SENT:
            return  # someone else already settled it
        if isinstance(call, PartnerResult):
            _settle(op, call, now)
        elif isinstance(call, AdapterTimeout):
            # It may have arrived. Do NOT send it again: ask the partner (reconciliation).
            op.state, op.last_error = OperationState.UNKNOWN, "AdapterTimeout"
            op.next_attempt_at = now + dt.timedelta(seconds=POLL_BASE_SECONDS)
            _log(op, OperationEventType.UNKNOWN, code="timeout", now=now)
            _announce(op, "unknown")
        else:  # it certainly did not arrive
            op.last_error = type(call).__name__[:64]
            if op.attempts >= op.max_attempts:
                op.state = OperationState.DEAD
                _log(op, OperationEventType.DEAD, code=op.last_error, now=now)
                _announce(op, "dead")
            else:
                op.state = OperationState.PENDING
                op.next_attempt_at = now + dt.timedelta(seconds=backoff_seconds(op.attempts))
                _log(op, OperationEventType.RETRY, code=op.last_error, now=now)
        op.save()


def send_due(*, clock: Clock | None = None, limit: int = 20) -> int:
    """One worker pass over this tenant's due operations. Returns how many were sent."""
    now = utc_now(clock)
    _park_suspended(now)
    _park_stopped(now)
    claimed = _claim_due(now, limit)
    terms = _Terms()
    for op in claimed:
        adapter = adapters.get(op.connector_key)
        view = _view(op)
        elapsed = 0.0
        if adapter is None:
            outcome: Any = AdapterUnavailable()  # not enabled here: treat as down
        else:
            outcome, elapsed = _timed(adapter.submit, view)  # NOT in a transaction
            if isinstance(outcome, Exception) and not isinstance(
                    outcome, (AdapterTimeout, AdapterUnavailable, AdapterUnsupported)):
                outcome = AdapterTimeout(type(outcome).__name__)  # an adapter bug: unknown, ask
        if adapter is not None:
            _circuit_after(op.connector_key, outcome, utc_now(clock), elapsed, terms)
        if isinstance(outcome, AdapterUnsupported):
            # It was refused as a format, not done: it waits (pending) while the connector is
            # halted, and goes again once a person has reset it.
            outcome = AdapterUnavailable("unsupported")
        _record_outcome(op.public_id, outcome, utc_now(clock))
    return len(claimed)


def recover_stuck(*, clock: Clock | None = None) -> int:
    """An operation left `sent` for too long means a worker died mid-call. It may or may not have
    reached the partner, so it becomes `unknown` (and reconciliation asks)."""
    now = utc_now(clock)
    fixed = 0
    with tenant_transaction():
        stuck = list(
            ExternalOperation.objects.select_for_update(skip_locked=True).filter(
                state=OperationState.SENT, sent_at__lte=now - STUCK_AFTER, **_scope()
            )
        )
        for op in stuck:
            op.state, op.last_error = OperationState.UNKNOWN, "WorkerLost"
            op.next_attempt_at = now
            op.save(update_fields=["state", "last_error", "next_attempt_at", "updated_at"])
            _log(op, OperationEventType.UNKNOWN, code="worker_lost", now=now)
            _announce(op, "unknown")
            fixed += 1
    return fixed


def hold_switched_off(*, clock: Clock | None = None) -> int:
    """T-55 (DEV-854): a person switched a partner off (suspended the version it speaks) while
    operations to it were still in flight. They were already held where they are (DEV-482); now
    each is marked once, its history says so, and an event gives it to the clinic that asked as
    work to settle, due within the clinic's response target. Nothing is sent, nothing deleted:
    if the partner is put back, they carry on and their final answer closes the work."""
    now = utc_now(clock)
    held = 0
    with tenant_transaction():
        candidates = list(
            ExternalOperation.objects.select_for_update(skip_locked=True)
            .filter(held_at__isnull=True, **_scope())
            .exclude(state__in=(*FINAL_STATES, OperationState.DEAD))
        )
        suspended: dict[str, bool] = {}
        for op in candidates:
            if op.connector_key not in suspended:
                suspended[op.connector_key] = _suspended(op.connector_key)
            if not suspended[op.connector_key]:
                continue
            op.held_at = now
            op.save(update_fields=["held_at", "updated_at"])
            _log(op, OperationEventType.HELD, code="partner_suspended", now=now)
            _announce(op, "held")
            held += 1
    return held


# --------------------------------------------------------------------------- reconciling


def reconcile_due(*, clock: Clock | None = None, limit: int = 20) -> int:
    """Ask the partner about operations that are `accepted` or `unknown` and due. Returns how many
    were asked."""
    now = utc_now(clock)
    _park_suspended(now)
    with tenant_transaction():
        due = _passable(
            list(
                ExternalOperation.objects.select_for_update(skip_locked=True)
                .filter(
                    state__in=[OperationState.ACCEPTED, OperationState.UNKNOWN],
                    next_attempt_at__lte=now,
                    **_scope(),
                )
                .order_by("next_attempt_at")[: limit * 5]
            ),
            now,
            limit,
        )
        for op in due:  # claim: push the next ask out
            op.polls += 1
            op.next_attempt_at = now + dt.timedelta(seconds=backoff_seconds(op.polls + 2))
            op.save(update_fields=["polls", "next_attempt_at", "updated_at"])
    terms = _Terms()
    for op in due:
        adapter = adapters.get(op.connector_key)
        answer: PartnerResult | None = None
        if adapter is not None:
            got, elapsed = _timed(adapter.query, _view(op))
            # No answer this time (an exception): try again later.
            answer = None if isinstance(got, Exception) else got
            _circuit_after(op.connector_key, got, utc_now(clock), elapsed, terms)
        _apply_answer(op.public_id, answer, adapter, utc_now(clock))
    return len(due)


def _apply_answer(
    op_ref: str, answer: PartnerResult | None, adapter: adapters.Adapter | None, now: dt.datetime
) -> None:
    with tenant_transaction():
        op = ExternalOperation.objects.select_for_update().get(public_id=op_ref, **_scope())
        if op.state not in (OperationState.ACCEPTED, OperationState.UNKNOWN):
            return
        if answer is not None and answer.outcome in (Outcome.CONFIRMED, Outcome.REJECTED):
            _settle(op, answer, now)
        elif (
            answer is not None
            and answer.outcome is Outcome.NOT_FOUND
            and (adapter is not None and adapter.idempotent)
        ):
            # The partner has no record and honours our key: sending again cannot do it twice.
            op.state = OperationState.PENDING
            op.next_attempt_at = now
            _log(op, OperationEventType.RETRY, code="not_found", now=now)
        elif (
            answer is not None
            and answer.outcome is Outcome.ACCEPTED
            and (op.state == OperationState.UNKNOWN)
        ):
            _settle(op, answer, now)
        if op.state in (OperationState.ACCEPTED, OperationState.UNKNOWN) and (
            op.polls >= op.max_polls
        ):
            op.state = OperationState.DEAD  # the partner never settled it
            _log(op, OperationEventType.DEAD, code="no_final_answer", now=now)
            _announce(op, "dead")
        op.save()


# --------------------------------------------------------------------------- people step in


def _may_have_arrived(op: ExternalOperation) -> bool:
    """True when the partner may already have the call: it acknowledged it, or it went out and no
    final answer ever came. False only when every try failed before reaching the partner."""
    return OperationEvent.objects.filter(
        operation=op,
        event_type__in=[OperationEventType.ACCEPTED, OperationEventType.UNKNOWN],
    ).exists()


def redrive(
    *, operation_ref: str, actor_ref: str, organization_ref: str = "", clock: Clock | None = None
) -> dict[str, Any]:
    """A person puts a dead operation back in the queue. The attempt counters start again.

    Only when sending again cannot do the thing twice (GHE-12 WF-T55, DEV-223): either the call
    certainly never reached the partner, or the partner honours our idempotency key. An operation
    that died WITHOUT a final answer may already have been done; for a partner that cannot promise
    idempotence it is refused, and a person checks with the partner and settles it by hand."""
    now = utc_now(clock)
    with transaction.atomic():
        op = _locked(operation_ref, organization_ref)
        if op.state != OperationState.DEAD:
            raise ZoikoError(ErrorCode.UNSAFE_REPLAY)
        if certification.is_suspended(op.connector_key):          # T-55: never send to it
            raise ZoikoError(ErrorCode.UNSAFE_REPLAY)
        if certification.changed_since_live(op.connector_key):    # T-48: certify it first
            raise ZoikoError(ErrorCode.UNSAFE_REPLAY)
        if _stopped_by_rule(op.operation_type, op.connector_key):     # AT34: still not allowed
            raise ZoikoError(ErrorCode.JURISDICTION_INACTIVE)
        adapter = adapters.get(op.connector_key)
        if _may_have_arrived(op) and not (adapter is not None and adapter.idempotent):
            raise ZoikoError(ErrorCode.UNSAFE_REPLAY)
        op.state, op.attempts, op.polls = OperationState.PENDING, 0, 0
        op.next_attempt_at = now
        op.save()
        _log(op, OperationEventType.REDRIVEN, actor_ref=actor_ref, now=now)
        record(
            actor_ref=actor_ref,
            action="connector.redrive",
            object_type="external_operation",
            object_ref=op.public_id,
            outcome=AuditOutcome.ALLOWED,
        )
        return operation_dict(op)


def resolve_by_hand(
    *,
    operation_ref: str,
    outcome: str,
    checked_by: object = None,
    reference: object = None,
    actor_ref: str,
    organization_ref: str = "",
    note: str | None = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """A person who has checked with the partner records the real outcome of an operation that
    is `unknown` or `dead`, or one held because its partner was switched off (DEV-854): settled,
    it is final, so it is never sent if the partner comes back. The history keeps WHO settled it.
    It is NOT the partner's word, so `is_source_confirmed()` stays false for it: it is the way out
    when the partner cannot be asked, never a way to claim the partner confirmed."""
    if outcome not in ("confirmed", "rejected"):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["outcome"])
    checked, rests_on = outcome, {}
    if checked_by is not None or reference is not None:      # DEV-613: how, and their reference
        if checked_by not in CHECKED_BY:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["checked_by"])
        number = " ".join(reference.split()) if isinstance(reference, str) else ""
        if not _REFERENCE.fullmatch(number):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["reference"])
        checked = f"{outcome}:{checked_by}:{number}"
        rests_on = {"checked_by": str(checked_by), "source_ref": number}
    how = _resolution_note(note)
    now = utc_now(clock)
    with transaction.atomic():
        op = _locked(operation_ref, organization_ref)
        held = op.held_at is not None and op.state in (
            OperationState.PENDING, OperationState.ACCEPTED)
        if op.state not in (OperationState.UNKNOWN, OperationState.DEAD) and not held:
            raise ZoikoError(ErrorCode.UNSAFE_REPLAY)
        op.settled_from = "held" if held else str(op.state)   # T-63: what was uncertain
        op.resolution_note = how
        op.state = OperationState(outcome)
        op.finished_at = now
        op.last_code = MANUAL_RESOLUTION
        op.save()
        _log(op, OperationEventType.RESOLVED, actor_ref=actor_ref, code=checked, now=now)
        _announce(op, outcome)
        record(
            actor_ref=actor_ref,
            action="connector.resolve",
            object_type="external_operation",
            object_ref=op.public_id,
            outcome=AuditOutcome.ALLOWED,
            # What the decision rests on: the partner's own reference (GHE-13 T-49).
            details=rests_on,
        )
        return operation_dict(op)


def cancel_unsent(
    *, subject_ref: str, operation_type: str, reason: str, actor_ref: str,
    clock: Clock | None = None,
) -> int:
    """T-35 (DEV-856): what we asked for is no longer wanted (the patient withdrew their agreement,
    the clinic cancelled). Operations about it that were NEVER sent (`pending`: queued, held, or
    waiting to try again after a call that certainly did not arrive) are cancelled, so a worker
    cannot send them later. One that may have arrived (sent, accepted, unknown) is left as it is:
    it cannot be taken back, and reconciliation still asks the partner. Call inside a transaction,
    in the space of the customer that asked. Returns how many were cancelled."""
    if not _REASON.match(reason or ""):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["reason"])
    now = utc_now(clock)
    rows = list(
        ExternalOperation.objects.select_for_update().filter(
            subject_ref=subject_ref, operation_type=operation_type,
            state=OperationState.PENDING, **_scope())
    )
    for op in rows:
        op.state, op.finished_at, op.last_code = OperationState.CANCELLED, now, reason
        op.save(update_fields=["state", "finished_at", "last_code", "updated_at"])
        _log(op, OperationEventType.CANCELLED, actor_ref=actor_ref, code=reason, now=now)
        _announce(op, "cancelled")
        record(
            actor_ref=actor_ref,
            action="connector.cancel_unsent",
            object_type="external_operation",
            object_ref=op.public_id,
            outcome=AuditOutcome.ALLOWED,
        )
    return len(rows)


_REASON = re.compile(r"^[a-z][a-z_]{2,40}$")


def _resolution_note(note: str | None) -> str:
    """How the person checked (T-63, DEV-855): None when a caller inside the product gives none;
    a person at the API must give one (see the view). 5 to 200 characters, one line, and never a
    patient identifier: it names the check, not the patient."""
    if note is None:
        return ""
    text = " ".join(str(note).split())
    if not 5 <= len(text) <= 200 or contains_nhs_number(text):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    return text


def _locked(operation_ref: str, organization_ref: str = "") -> ExternalOperation:
    rows = ExternalOperation.objects.select_for_update().filter(public_id=operation_ref, **_scope())
    if organization_ref:
        rows = rows.filter(organization_ref=organization_ref)
    op = rows.first()
    if op is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return op


# --------------------------------------------------------------------------- reading


def get_operation(operation_ref: str, organization_ref: str = "") -> dict[str, Any]:
    rows = ExternalOperation.objects.filter(public_id=operation_ref, **_scope())
    if organization_ref:
        rows = rows.filter(organization_ref=organization_ref)
    op = rows.first()
    if op is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return operation_dict(op)


def list_operations(
    *, state: str = "", subject_ref: str = "", organization_ref: str = "", limit: int = 200
) -> list[dict[str, Any]]:
    rows = ExternalOperation.objects.filter(**_scope())
    if organization_ref:
        rows = rows.filter(organization_ref=organization_ref)
    if state:
        rows = rows.filter(state=state)
    if subject_ref:
        rows = rows.filter(subject_ref=subject_ref)
    return [operation_dict(o) for o in rows.order_by("-created_at")[:limit]]


def operation_history(operation_ref: str, organization_ref: str = "") -> dict[str, Any]:
    """The steps of one operation, oldest first, and whether the chain still checks out."""
    scope = _scope()
    candidates = ExternalOperation.objects.filter(public_id=operation_ref, **scope)
    if organization_ref:
        candidates = candidates.filter(organization_ref=organization_ref)
    op = candidates.first()
    if op is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    rows = list(
        OperationEvent.objects.select_related("operation")
        .filter(operation=op, **scope)
        .order_by("seq")
    )
    ok, bad = verify_chain(rows, _parts)
    return {
        "operation_ref": op.public_id,
        "state": op.state,
        "chain_ok": ok,
        "bad_seq": bad,
        "events": [
            {
                "seq": r.seq,
                "event_type": r.event_type,
                "state_after": r.state_after,
                "actor_ref": r.actor_ref,
                "code": r.code,
                "occurred_at": r.occurred_at.isoformat(),
            }
            for r in rows
        ],
    }
