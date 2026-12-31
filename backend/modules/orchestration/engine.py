"""Running a workflow: start, move forward on evidence, hold, cancel, close, time out (GHE-12).

The rules that matter, each with the spec section it comes from:

* A step moves forward only to the NEXT state of the definition, and only with evidence of the right
  kind (section 04). Transport receipts, read receipts, elapsed time, payment or a silent
  partner are refused by name: they are the "disallowed shortcuts".
* Every move names the version it expects to find (compare-and-swap, WF-04). A stale version is a
  conflict to re-read, never retried blindly. A repeated idempotency key returns the first answer.
* Only the instance's accountable owner (or a clinic administrator) may move it.
* Health (clear / at risk / exception / reconciling) is a separate overlay, never a shortcut
  through the states (WF-03).
* Closing needs the closure predicate (WF-07): at the last step before "closed", no exception or
  reconciling overlay, no escalation still waiting for a person. It stores a digest of the whole
  history. "Closed" does not mean recovered or treated.
* A timer running out marks the instance at risk and opens an escalation for a named person. Only a
  person recording that a human was reached closes it; nothing automatic ever does (WF-08).
* Every step is in one chain, written in the same transaction as the change it describes.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q

from foundation import crypto
from foundation.cell_context import require_context, tenant_transaction
from foundation.chain import GENESIS, chain_digest, verify_chain
from foundation.errors import ErrorCode, ZoikoError
from foundation.models import OutboxEvent
from foundation.outbox import emit
from foundation.timeutil import UTC, Clock, utc_now
from modules.catalog import api as catalog
from modules.evidence.api import AuditOutcome, record
from modules.integration import api as integration
from modules.jurisdiction import api as jurisdiction
from modules.policy import api as policy
from modules.trust import api as trust
from modules.waitlist import api as waitlist

from .definitions import CLINICAL, plan_ready, require_plan
from .models import (
    DefinitionStatus,
    Escalation,
    EscalationStatus,
    Overlay,
    State,
    TimerStatus,
    Transition,
    WorkflowDefinition,
    WorkflowInstance,
    WorkflowTimer,
)

WRITE = "write:workflow"
READ = "read:workflow"
STAFF_ROLES = frozenset({"R04", "R13"})
ADMIN_ROLE = "R13"
TERMINAL = frozenset({"closed", "cancelled"})
# A review or a handoff is the responsible person's own act: an administrator may not enter it on
# their behalf (GHE-12 WF-T53). To act, the administrator must first make themselves accountable,
# which is a visible, audited step.
OWNER_ONLY_TARGETS = frozenset({"clinical_reviewed", "handoff_acknowledged"})

# The evidence a move INTO each state needs (GHE-12 section 04).
EDGE_EVIDENCE = {
    "validated": "validation",
    "accepted": "acceptance_attestation",
    "in_progress": "work_start",
    "output_available": "output_reference",
    "clinical_reviewed": "review_attestation",
    "handoff_acknowledged": "handoff_acceptance",
    "closed": "closure_evidence",
    "cancelled": "cancellation_authorization",
    "blocked": "block_reason",
}
EXTRA_KINDS = {"request_origin", "block_resolution", "exception_resolution"}
ALLOWED_KINDS = frozenset(EDGE_EVIDENCE.values()) | EXTRA_KINDS
# "Disallowed shortcuts": things that happen but prove none of the facts above.
REFUSED_KINDS = frozenset({
    "transport_ack", "email_sent", "tcp_ok", "read_receipt", "viewed", "download",
    "elapsed_time", "payment_received", "partner_silent", "notification_delivered"})
MAX_EVIDENCE = 8
# GHE-08 AT18 (DEV-821): a clinical review's attestation is signed by Zoiko for the signed-in
# reviewer, with a key kept outside the database, over the reviewer, the workflow, the time and
# every piece of evidence given with it. A caller can never send a signature (check_evidence
# refuses the keys), and a review step without a valid one fails replay: the workflow is frozen,
# cannot close, and check_workflow_history raises the safety incident.
REVIEW_SEAL = "review-attestation-v1"
_REF = re.compile(r"^[A-Za-z0-9._:-]{4,64}$")
_SUBJECT = re.compile(r"^[A-Za-z0-9_-]{4,40}$")
_IDEM = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def _conflict() -> ZoikoError:
    return ZoikoError(ErrorCode.CONFLICT_VERSION)


def _clean_note(value: str, low: int = 0) -> str:
    text = " ".join((value or "").split())
    if len(text) > 300 or len(text) < low or any(ord(ch) < 32 for ch in text):
        raise _bad("note")
    return text


SOURCE_SKEW = dt.timedelta(minutes=5)     # clocks at a source may run a little ahead of ours


def _source_time(value: Any, now: dt.datetime) -> str:
    """When the evidence came into being at its source (GHE-12 WF-T31, DEV-225): an instant with
    its offset, never in the future beyond a small clock skew. Kept apart from when we processed
    it, so evidence delivered late keeps its true time and the order of steps stays ours."""
    if not isinstance(value, str):
        raise _bad("evidence")
    try:
        at = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise _bad("evidence") from None
    if at.tzinfo is None or at > now + SOURCE_SKEW:
        raise _bad("evidence")
    return at.astimezone(UTC).isoformat()


MAX_SOURCE_VERSION = 1_000_000


def check_evidence(items: Any, required: str | None, now: dt.datetime | None = None
                   ) -> list[dict[str, Any]]:
    """Typed, small, and never a transport receipt. `required` must be present. Each item may say
    when it happened at its source (`at`)."""
    if items is None:
        items = []
    if not isinstance(items, list) or len(items) > MAX_EVIDENCE:
        raise _bad("evidence")
    clean: list[dict[str, Any]] = []
    for item in items:
        if (not isinstance(item, dict) or not {"kind", "ref"} <= set(item)
                or set(item) - {"kind", "ref", "at", "version"}):
            raise _bad("evidence")
        kind, ref = item["kind"], item["ref"]
        if (not isinstance(kind, str) or kind in REFUSED_KINDS or kind not in ALLOWED_KINDS
                or not isinstance(ref, str) or not _REF.match(ref)):
            raise _bad("evidence")
        entry: dict[str, Any] = {"kind": kind, "ref": ref}
        if "at" in item:
            entry["at"] = _source_time(item["at"], now or utc_now())
        if "version" in item:                    # which version of it (WF-T21, DEV-501)
            version = item["version"]
            if isinstance(version, bool) or not isinstance(version, int) or not (
                    1 <= version <= MAX_SOURCE_VERSION):
                raise _bad("evidence")
            entry["version"] = version
        clean.append(entry)
    if required and not any(e["kind"] == required for e in clean):
        raise _bad("evidence")
    return clean


def _review_payload(inst_ref: str, actor: str, at: dt.datetime,
                    evidence: list[dict[str, Any]]) -> tuple[str, ...]:
    unsigned = [{k: v for k, v in e.items() if k not in ("signer", "signature")}
                for e in evidence]
    return (REVIEW_SEAL, inst_ref, actor, at.astimezone(UTC).isoformat(),
            json.dumps(unsigned, sort_keys=True))


def _sign_review(inst: WorkflowInstance, actor: str, clean: list[dict[str, Any]],
                 now: dt.datetime) -> list[dict[str, Any]]:
    signature = crypto.seal(*_review_payload(inst.public_id, actor, now, clean))
    return [dict(e, signer=actor, signature=signature) if e["kind"] == "review_attestation"
            else e for e in clean]


def review_signed(row: Transition) -> bool:
    """True when this clinical review step carries Zoiko's valid signature for its own reviewer."""
    items = [e for e in row.evidence if e.get("kind") == "review_attestation"]
    if not items:
        return False
    payload = _review_payload(row.instance.public_id, row.actor_ref, row.occurred_at,
                              row.evidence)
    return all(e.get("signer") == row.actor_ref and isinstance(e.get("signature"), str)
               and crypto.seal_ok(e["signature"], *payload) for e in items)


def _tell_partners_cancelled(inst: WorkflowInstance) -> None:
    """GHE-12 WF-T27 (DEV-827, decided 21 Dec 2026): a cancelled workflow is announced to every
    partner key that acted on it (moved it or marked its outcome unknown), one event each, by
    reference. The webhook sender gives it only to that partner's own addresses."""
    actors = set(Transition.objects.filter(instance=inst, **_scope())
                 .values_list("actor_ref", flat=True))
    for client_ref in sorted(integration.partner_keys_among(actors)):
        emit(event_type="partner_workflow.cancelled.v1", aggregate_type="workflow",
             aggregate_ref=inst.public_id,
             payload={"instance_ref": inst.public_id, "partner_client_ref": client_ref,
                      "state": "cancelled"},
             ordering_key=inst.public_id)


def ask_partners_for_update(
    *, instance_ref: str, organization_ref: str, actor_public_id: str,
    decision: policy.Decision, clock: Clock | None = None,
) -> dict[str, Any]:
    """GHE-16 TC57 (DEV-769): staff ask every partner key that acted on this workflow for an
    update. One request each, by reference; the webhook sender gives it, as a FHIR
    CommunicationRequest, only to that partner's own addresses. The same partner is asked at most
    once an hour for the same workflow. Returns who was asked and who had just been asked."""
    _receipt(decision, actor_public_id, organization_ref)
    now = utc_now(clock)
    with transaction.atomic():
        inst = _find(instance_ref, organization_ref)
        if inst.state in (State.CLOSED, State.CANCELLED):
            raise _conflict()
        actors = set(Transition.objects.filter(instance=inst, **_scope())
                     .values_list("actor_ref", flat=True))
        asked = already = 0
        hour = now.strftime("%Y%m%d%H")
        for client_ref in sorted(integration.partner_keys_among(actors)):
            key = f"update-request:{inst.public_id}:{client_ref}:{hour}"
            fresh = not OutboxEvent.objects.filter(dedupe_key=key).exists()
            emit(
                event_type="partner_workflow.update_requested.v1", aggregate_type="workflow",
                aggregate_ref=inst.public_id,
                payload={"instance_ref": inst.public_id, "partner_client_ref": client_ref,
                         "request_ref": hashlib.sha256(key.encode()).hexdigest()[:20]},
                ordering_key=inst.public_id, dedupe_key=key)
            asked += int(fresh)
            already += int(not fresh)
        record(actor_ref=actor_public_id, action="orchestration.partner_update_requested",
               object_type="workflow_instance", object_ref=inst.public_id,
               outcome=AuditOutcome.ALLOWED)
        return {"asked": asked, "already_asked": already}


# ------------------------------------------------------------------ the chain of steps
def _parts(row: Transition) -> list[Any]:
    return [row.instance.public_id, row.kind, row.from_state, row.to_state, row.overlay_after,
            row.actor_ref, json.dumps(row.evidence, sort_keys=True), row.note,
            row.definition_version, row.occurred_at.isoformat()]


def _append(
    inst: WorkflowInstance, kind: str, from_state: str, *, actor: str, role: str = "",
    purpose: str = "", evidence: list[dict[str, Any]] | None = None, note: str = "",
    idem: str = "", decision_ref: str = "", now: dt.datetime,
) -> Transition:
    last = Transition.objects.filter(instance=inst, **_scope()).order_by("-seq").first()
    seq = last.seq + 1 if last else 1
    prev = last.record_digest if last else GENESIS
    row = Transition(
        instance=inst, seq=seq, kind=kind, from_state=from_state, to_state=inst.state,
        overlay_after=inst.overlay, actor_ref=actor, role_code=role, purpose=purpose[:32],
        evidence=evidence or [], note=note, idempotency_key=idem,
        definition_version=inst.definition_version, policy_digest=policy.POLICY_DIGEST,
        decision_ref=decision_ref, occurred_at=now, prev_digest=prev, record_digest="",
        **_scope())
    row.record_digest = chain_digest(prev, seq, *_parts(row))
    try:
        with transaction.atomic():
            row.save()
    except IntegrityError:
        raise _conflict() from None
    # In the same transaction as the step, so a step that commits always has its event and one that
    # rolls back never does (GHE-12 WF-T43, DEV-153). References only.
    emit(event_type="workflow.changed.v1", aggregate_type="workflow", aggregate_ref=inst.public_id,
         payload={"instance_ref": inst.public_id, "kind": kind, "state": inst.state,
                  "overlay": inst.overlay},
         ordering_key=inst.public_id)
    return row


def replay(inst: WorkflowInstance) -> dict[str, Any]:
    """Rebuild what the instance should look like from its history alone and compare (WF-14).
    Every step changes the version by exactly one, so the version must equal the number of steps."""
    rows = list(Transition.objects.select_related("instance").filter(
        instance=inst, **_scope()).order_by("seq"))
    intact, bad = verify_chain(rows, _parts)
    problems = [] if intact else ["history"]
    if rows:
        last = rows[-1]
        if last.to_state != inst.state:
            problems.append("state")
        if last.overlay_after != inst.overlay:
            problems.append("overlay")
        owners = [r.note for r in rows if r.kind == "owner"]
        if owners and owners[-1] != inst.owner_ref:
            problems.append("owner")
        if len(rows) != inst.entity_version:
            problems.append("version")
        if any(r.kind == "transition" and r.to_state == "clinical_reviewed"
               and not review_signed(r) for r in rows):
            problems.append("unsigned_review")                # AT18 (DEV-821)
    else:
        problems.append("history")
    return {"ok": not problems, "problems": problems, "first_bad_step": bad, "steps": len(rows)}


def _hold_if_broken(inst: WorkflowInstance) -> None:
    """A workflow whose history no longer agrees with itself is frozen until a person looks: it
    must not move on top of evidence nobody can trust (WF-T32, WF-T33)."""
    if not replay(inst)["ok"]:
        raise ZoikoError(ErrorCode.HOLD_ACTIVE)


def history(instance_ref: str, organization_ref: str) -> dict[str, Any]:
    inst = _find(instance_ref, organization_ref, lock=False)
    rows = list(Transition.objects.select_related("instance").filter(
        instance=inst, **_scope()).order_by("seq"))
    ok, bad = verify_chain(rows, _parts)
    return {
        "instance": instance_dict(inst), "chain_ok": ok, "bad_seq": bad,
        "replay": replay(inst),
        "steps": [{
            "seq": r.seq, "kind": r.kind, "from_state": r.from_state, "to_state": r.to_state,
            "overlay": r.overlay_after, "actor": r.actor_ref, "role": r.role_code,
            "evidence": r.evidence, "note": r.note, "occurred_at": r.occurred_at.isoformat(),
            # WF-T31: evidence that happened at its source before we processed it (delivered late)
            "late_evidence": [e for e in r.evidence if e.get("at")
                              and dt.datetime.fromisoformat(e["at"]) < r.occurred_at],
            "definition_version": r.definition_version, "decision": r.decision_ref}
            for r in rows],
    }


def closure_export(
    instance_ref: str, organization_ref: str, actor_public_id: str,
) -> dict[str, Any]:
    """GHE-12 WF-T34 (DEV-453): the record of a CLOSED workflow for someone outside the care
    team, with no clinical disclosure. It carries the path, states, times, roles, the closure
    digest and whether the history chain is intact. It never carries free-text notes, and for a
    clinical step (a review or a handoff) not its evidence either: only that one was recorded.
    Clinical detail stays in the clinical record. Each export is audited."""
    inst = _find(instance_ref, organization_ref, lock=False)
    if inst.state != "closed":
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    rows = list(Transition.objects.select_related("instance").filter(
        instance=inst, **_scope()).order_by("seq"))
    ok, _ = verify_chain(rows, _parts)
    steps = []
    for r in rows:
        clinical = r.to_state in CLINICAL
        steps.append({
            "seq": r.seq, "kind": r.kind, "from_state": r.from_state, "to_state": r.to_state,
            "role": r.role_code, "occurred_at": r.occurred_at.isoformat(),
            "evidence": [] if clinical else [
                {"kind": e.get("kind", ""), "ref": e.get("ref", "")} for e in r.evidence],
            "clinical_step": clinical,
        })
    record(actor_ref=actor_public_id, action="workflow.closure_export", object_type="workflow",
           object_ref=inst.public_id, outcome=AuditOutcome.ALLOWED)
    return {
        "workflow": inst.public_id, "definition": inst.definition_key,
        "definition_version": inst.definition_version, "journey": inst.journey,
        "subject_ref": inst.subject_ref, "created_at": inst.created_at.isoformat(),
        "closed_at": inst.closed_at.isoformat() if inst.closed_at else None,
        "closure_digest": inst.closure_digest, "chain_ok": ok, "steps": steps,
        "withheld": ["notes", "clinical_evidence"],
    }


# ------------------------------------------------------------------ looking things up
def _find(ref: str, organization_ref: str, *, lock: bool = True) -> WorkflowInstance:
    query = WorkflowInstance.objects.select_related("definition")
    if lock:
        query = query.select_for_update(of=("self",))
    found = query.filter(public_id=ref, organization_ref=organization_ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


def instance_dict(inst: WorkflowInstance) -> dict[str, Any]:
    timers = WorkflowTimer.objects.filter(
        instance=inst, status=TimerStatus.PENDING, **_scope()).order_by("due_at")
    waiting = Escalation.objects.filter(
        instance=inst, status=EscalationStatus.OPEN, **_scope()).count()
    return {
        "public_id": inst.public_id, "definition": inst.definition_key,
        "definition_version": inst.definition_version, "journey": inst.journey,
        "subject_ref": inst.subject_ref, "organization_ref": inst.organization_ref,
        "state": inst.state, "overlay": inst.overlay, "owner": inst.owner_ref,
        "version": inst.entity_version, "created_at": inst.created_at.isoformat(),
        "closed_at": inst.closed_at.isoformat() if inst.closed_at else None,
        "closure_digest": inst.closure_digest, "blocked_owner": inst.blocked_owner_ref,
        "open_escalations": waiting,
        "timers": [{"kind": t.kind, "due_at": t.due_at.isoformat(), "watches": t.watches_state}
                   for t in timers],
        "path": list(inst.definition.path),
        "output": (recorded_output(inst)
                   if inst.state not in ("requested", "validated", "accepted", "in_progress")
                   else None),
    }


def _receipt(decision: policy.Decision, actor: str, organization_ref: str) -> None:
    policy.check_receipt(decision, actor_public_id=actor, operation=WRITE,
                         organization_public_id=organization_ref)
    if decision.role_code not in STAFF_ROLES:
        raise ZoikoError(ErrorCode.POLICY_DENIED)


def _may_commit(inst: WorkflowInstance, actor: str, decision: policy.Decision) -> None:
    """Only the accountable owner (or a clinic administrator) may move an instance (WF-04)."""
    if actor != inst.owner_ref and decision.role_code != ADMIN_ROLE:
        raise ZoikoError(ErrorCode.POLICY_DENIED)


def _check_owner(owner_ref: str) -> None:
    if owner_ref not in trust.actor_labels():
        raise _bad("owner")


# ------------------------------------------------------------------ timers
def _clinical_must_be_on(definition: Any) -> None:
    """GHE-12 WF-T07: the clinical switch is checked every time a clinical path runs, not only when
    it was published. Switching it off later stops new clinical workflows and stops existing ones
    moving forward; cancelling and blocking stay possible so nothing is stranded."""
    on = getattr(settings, "WORKFLOW_CLINICAL_ENABLED", False)
    if set(definition.path) & CLINICAL and not on:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    require_plan(definition)       # GHE-16 TC32: and an approved safety plan, checked every time


def _stale_timers(inst: WorkflowInstance, only_state: str | None = None) -> None:
    pending = WorkflowTimer.objects.filter(
        instance=inst, status=TimerStatus.PENDING, **_scope())
    if only_state:
        pending = pending.filter(watches_state=only_state)
    pending.update(status=TimerStatus.STALE)


def _due(item: dict[str, Any], organization_ref: str, now: dt.datetime) -> dt.datetime:
    """When a timer runs out: fixed minutes, or the clinic's own setting as it is NOW (DEV-394).
    The answer is copied onto the timer, so a later change of setting never moves it."""
    if "after_minutes" in item:
        return now + dt.timedelta(minutes=item["after_minutes"])
    times = int(item.get("times", 1))
    if item["after_setting"] == "offer_window":
        return now + dt.timedelta(hours=waitlist.offer_hours_for(organization_ref) * times)
    due = now
    for _ in range(times):        # the response target, counted in the clinic's opening hours
        due = catalog.response_due(organization_ref, due)
    return due


def _start_timers(inst: WorkflowInstance, now: dt.datetime) -> None:
    for item in inst.definition.timer_policies:
        if item["state"] == inst.state:
            WorkflowTimer.objects.create(
                instance=inst, kind=item["kind"], watches_state=inst.state,
                due_at=_due(item, inst.organization_ref, now),
                owner_ref=inst.owner_ref, **_scope())


# ------------------------------------------------------------------ starting
def _received_referral(subject_ref: str, organization_ref: str) -> None:
    """GHE-12 WF-T08: a person starts the referral journey (J2) only for a referral this clinic
    received, so only for a patient the clinic has been asked to see."""
    from modules.referral import api as referral

    try:
        found = referral.get_referral(subject_ref)
    except ZoikoError as exc:
        if exc.code != ErrorCode.NOT_FOUND:
            raise
        raise _bad("subject_ref") from None
    if found["destination_organization_ref"] != organization_ref:
        raise _bad("subject_ref")


def start(
    *, definition_key: str, subject_ref: str, organization_ref: str, owner_ref: str,
    evidence: Any, purpose: str, actor_public_id: str, decision: policy.Decision,
    idempotency_key: str = "", enabled_capabilities: frozenset[str] | None = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """NONE -> REQUESTED. Needs a staff actor, the request origin as evidence, a named owner.

    With an idempotency key, asking again gives the first answer (and `replayed` true) without a
    second workflow; the same key with a different request is a conflict."""
    _receipt(decision, actor_public_id, organization_ref)
    if not _SUBJECT.match(subject_ref or ""):
        raise _bad("subject_ref")
    if idempotency_key and not _IDEM.match(idempotency_key):
        raise _bad("idempotency_key")
    clean = check_evidence(evidence, "request_origin")
    _check_owner(owner_ref)
    now = utc_now(clock)
    digest = hashlib.sha256(json.dumps(
        [definition_key, subject_ref, organization_ref, owner_ref]).encode()).hexdigest()
    with transaction.atomic():
        if idempotency_key:
            earlier = WorkflowInstance.objects.select_related("definition").filter(
                start_key=idempotency_key, **_scope()).first()
            if earlier is not None:
                if earlier.start_digest != digest or earlier.organization_ref != organization_ref:
                    raise _conflict()
                return {**instance_dict(earlier), "replayed": True}
        definition = (WorkflowDefinition.objects.filter(
            key=definition_key, status=DefinitionStatus.PUBLISHED, **_scope())
            .order_by("-version").first())
        if definition is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        _clinical_must_be_on(definition)
        if definition.journey == "referral":
            _received_referral(subject_ref, organization_ref)
        # GHE-12 WF-T01 (DEV-156): a definition that needs country-pack capabilities starts only
        # where a signed, current pack switches every one of them on. No answer means no.
        if set(definition.required_capabilities) - (enabled_capabilities or frozenset()):
            raise ZoikoError(ErrorCode.JURISDICTION_INACTIVE)
        inst = WorkflowInstance(
            definition=definition, definition_key=definition.key,
            definition_version=definition.version, journey=definition.journey,
            organization_ref=organization_ref, subject_ref=subject_ref, owner_ref=owner_ref,
            state=State.REQUESTED, overlay=Overlay.CLEAR, start_key=idempotency_key,
            start_digest=digest if idempotency_key else "", **_scope())
        try:
            with transaction.atomic():
                inst.save()
        except IntegrityError:
            raise _conflict() from None          # this subject already has one running
        _append(inst, "transition", "", actor=actor_public_id, role=decision.role_code,
                purpose=purpose, evidence=clean, decision_ref=decision.decision_public_id,
                now=now)
        _start_timers(inst, now)
        record(actor_ref=actor_public_id, action="orchestration.requested",
               object_type="workflow_instance", object_ref=inst.public_id,
               outcome=AuditOutcome.ALLOWED)
        return {**instance_dict(inst), "replayed": False}


def start_automatically(
    *, definition_key: str, subject_ref: str, organization_ref: str, owner_ref: str,
    clock: Clock | None = None,
) -> dict[str, Any] | None:
    """Start a standard journey because something happened (a referral arrived, a person joined
    the waiting list), not because a person asked (DEV-395, decided 27 Nov 2026).

    Only where the clinic itself published that journey: no published definition, nothing starts.
    Everything else the engine insists on still holds: a named accountable person (or the
    administrator who published the journey when there is none), the event's reference as the
    request origin, the clinical switch and the country pack. The step is recorded as "system".
    Starting twice for the same thing gives the first journey; it never makes a second."""
    if not _SUBJECT.match(subject_ref or ""):
        return None
    now = utc_now(clock)
    with transaction.atomic():
        definition = (WorkflowDefinition.objects.filter(
            key=definition_key, status=DefinitionStatus.PUBLISHED, **_scope())
            .order_by("-version").first())
        if definition is None:
            return None                                   # the clinic has not chosen this journey
        if set(definition.path) & CLINICAL and not getattr(
                settings, "WORKFLOW_CLINICAL_ENABLED", False):
            return None
        if not plan_ready(definition):
            return None                                   # TC32: no approved safety plan
        if definition.required_capabilities:
            from modules.jurisdiction import api as jurisdiction

            enabled = jurisdiction.customer_capabilities(require_context().tenant_id)
            if set(definition.required_capabilities) - set(enabled):
                return None
        start_key = f"auto.{subject_ref}"
        earlier = WorkflowInstance.objects.select_related("definition").filter(
            start_key=start_key, **_scope()).first()
        if earlier is not None:
            return instance_dict(earlier)
        labels = trust.actor_labels()
        owner = owner_ref if owner_ref in labels else definition.published_by_ref
        if owner not in labels:
            return None                                   # nobody to be accountable: do not invent
        inst = WorkflowInstance(
            definition=definition, definition_key=definition.key,
            definition_version=definition.version, journey=definition.journey,
            organization_ref=organization_ref, subject_ref=subject_ref, owner_ref=owner,
            state=State.REQUESTED, overlay=Overlay.CLEAR, start_key=start_key,
            start_digest="", **_scope())
        try:
            with transaction.atomic():
                inst.save()
        except IntegrityError:
            return None                                   # one is already running for it
        _append(inst, "transition", "", actor="system", purpose="OPERATIONS",
                evidence=[{"kind": "request_origin", "ref": subject_ref}], now=now)
        _start_timers(inst, now)
        record(actor_ref="system", action="orchestration.requested_automatically",
               object_type="workflow_instance", object_ref=inst.public_id,
               outcome=AuditOutcome.ALLOWED)
        return instance_dict(inst)


def advance_automatically(
    *, definition_key: str, subject_ref: str, to_state: str, evidence_ref: str,
    at: dt.datetime | None = None, note: str = "", clock: Clock | None = None,
) -> dict[str, Any] | None:
    """Move a standard journey because its own module recorded what happened (DEV-407, decided
    30 Nov 2026: the module's record IS the evidence). For example a referral acknowledged moves
    the referral journey to "validated"; a waiting-list entry booked moves its journey to
    "in_progress".

    The engine's rules still hold, step by step: only forward along the path, each state entered
    with the evidence kind it needs (the source record, named by `evidence_ref`, with the time it
    happened there), recorded as "system", once (a repeat is a no-op). When the source jumped ahead
    (a referral accepted without being acknowledged first), the states in between are entered one
    at a time on the same record. `to_state` "cancelled" cancels with that record as authority.

    Never: closing (a person closes, under the closure predicate), moving a blocked, broken or
    finished journey, or moving a clinical path while the clinical switch is off or the country
    pack no longer allows it. In each of those cases nothing moves and None is returned; any
    timer keeps running, so a missed deadline still escalates to the accountable person."""
    if to_state == "closed" or not _REF.match(evidence_ref or ""):
        return None
    now = utc_now(clock)
    with transaction.atomic():
        inst = (WorkflowInstance.objects.select_related("definition")
                .select_for_update(of=("self",))
                .filter(definition_key=definition_key, subject_ref=subject_ref, **_scope())
                .exclude(state__in=TERMINAL).first())
        if inst is None:
            return None
        moved, _why = move_on_record(inst, to_state, evidence_ref, actor="system",
                                     idem_prefix=f"auto.{inst.public_id[:12]}", at=at, note=note,
                                     now=now)
        return moved


def move_on_record(
    inst: WorkflowInstance, to_state: str, evidence_ref: str, *, actor: str, idem_prefix: str,
    at: dt.datetime | None, note: str, now: dt.datetime,
) -> tuple[dict[str, Any] | None, str]:
    """The locked instance moves forward to `to_state` on a record someone else made (its own
    module's, DEV-407, or a partner's message, DEV-499), one state at a time, each with its evidence
    kind. Returns (the instance, "") or (None, why nothing moved)."""
    if inst.state in TERMINAL:
        return None, "finished"
    if inst.state == State.BLOCKED:
        return None, "blocked"
    path = list(inst.definition.path)
    if to_state != "cancelled":
        if to_state not in path:
            return None, "not_on_path"
        if set(path) & CLINICAL and not getattr(settings, "WORKFLOW_CLINICAL_ENABLED", False):
            return None, "clinical_off"
        if not plan_ready(inst.definition):
            return None, "no_safety_plan"                  # TC32: no approved safety plan
        if inst.definition.required_capabilities:
            from modules.jurisdiction import api as jurisdiction

            enabled = jurisdiction.customer_capabilities(require_context().tenant_id)
            if set(inst.definition.required_capabilities) - set(enabled):
                return None, "country_rules"
        if path.index(to_state) <= path.index(inst.state):
            return instance_dict(inst), ""                 # already there or further on
    if not replay(inst)["ok"]:
        return None, "frozen"                              # a person must look first
    when = {"at": at.astimezone(UTC).isoformat()} if at else {}
    targets = (["cancelled"] if to_state == "cancelled"
               else path[path.index(inst.state) + 1: path.index(to_state) + 1])
    if set(targets) & OWNER_ONLY_TARGETS:
        return None, "needs_a_person"            # a review or handoff is a person's own act
    for target in targets:
        idem = f"{idem_prefix}.{target}"[:64]
        if _seen(inst, idem) is not None:
            continue
        old = inst.state
        _stale_timers(inst)
        inst.state = State(target)
        inst.entity_version += 1
        inst.save()
        _append(inst, "transition", old, actor=actor, purpose="OPERATIONS",
                evidence=[{"kind": EDGE_EVIDENCE[target], "ref": evidence_ref, **when}],
                note=_clean_note(note) if target == "cancelled" else "", idem=idem, now=now)
        if target not in TERMINAL:
            _start_timers(inst, now)
        if target == "cancelled":
            _tell_partners_cancelled(inst)                # WF-T27 (DEV-827)
        record(actor_ref=actor, action=f"orchestration.{target}_automatically",
               object_type="workflow_instance", object_ref=inst.public_id,
               outcome=AuditOutcome.ALLOWED, source_ref=_audit_ref(evidence_ref))
    return instance_dict(inst), ""


_AUDIT_REF = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


def _audit_ref(ref: Any) -> str:
    """The evidence a move rested on, for the audit row (DEV-506): kept only if it is a plain
    reference the audit record accepts; anything else is left out rather than refused, so the move
    itself never fails over its audit label."""
    text = str(ref or "")
    return text if _AUDIT_REF.match(text) else ""


def mark_reconciling(inst: WorkflowInstance, evidence_ref: str, *, actor: str,
                     now: dt.datetime) -> dict[str, Any]:
    """The locked instance's outside outcome is unknown (GHE-12 WF-T45): health "reconciling",
    which blocks closing until a person clears it with evidence of the resolution (WF-T54). The
    state never changes. Marking it again changes nothing."""
    if inst.overlay != Overlay.RECONCILING:
        inst.overlay = Overlay.RECONCILING
        inst.entity_version += 1
        inst.save()
        _append(inst, "overlay", inst.state, actor=actor,
                evidence=[{"kind": "request_origin", "ref": evidence_ref}],
                note="Outcome not known by the partner", now=now)
        record(actor_ref=actor, action="orchestration.overlay_reconciling",
               object_type="workflow_instance", object_ref=inst.public_id,
               outcome=AuditOutcome.ALLOWED, source_ref=_audit_ref(evidence_ref))
    return instance_dict(inst)


def subjects_moved_on(definition_key: str, evidence_ref: str) -> list[str]:
    """The journeys (by subject) a source record has already moved, for a later step that only
    knows that record: a waiting-list entry booked names the booking; the booking's attendance then
    finds the entry's journey through it (DEV-407)."""
    if not _REF.match(evidence_ref or ""):
        return []
    rows = Transition.objects.filter(
        instance__definition_key=definition_key, evidence__contains=[{"ref": evidence_ref}],
        **_scope()).values_list("instance__subject_ref", flat=True)
    return sorted(set(rows))


# ------------------------------------------------------------------ moving
def _seen(inst: WorkflowInstance, idem: str) -> Transition | None:
    if not idem:
        return None
    return Transition.objects.filter(instance=inst, idempotency_key=idem, **_scope()).first()


def recorded_output(inst: WorkflowInstance) -> dict[str, Any] | None:
    """The output this workflow received: the output reference (and its version, when the source
    gave one) recorded when it became "output available"."""
    row = (Transition.objects.filter(instance=inst, kind="transition",
                                     to_state="output_available", **_scope())
           .order_by("-seq").first())
    for item in (row.evidence if row else []):
        if item.get("kind") == "output_reference":
            return {k: item[k] for k in ("ref", "version") if k in item}
    return None


def _review_names_the_output(inst: WorkflowInstance, clean: list[dict[str, Any]]) -> None:
    """GHE-12 WF-T21 (DEV-501): a clinical review attests ONE result. It must name the output this
    workflow received, the same reference and the same version, so a review of another result, or
    of an older version, is never recorded as reviewing this one."""
    output = recorded_output(inst)
    if output is None:
        return                                        # nothing recorded to compare against
    named = [{k: e[k] for k in ("ref", "version") if k in e}
             for e in clean if e["kind"] == "output_reference"]
    if output not in named:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["reviewed_output"])


def _closure_blockers(inst: WorkflowInstance) -> list[str]:
    path = list(inst.definition.path)
    blockers = []
    if inst.state != path[-2]:
        blockers.append("not_at_last_step")
    if inst.overlay in (Overlay.EXCEPTION, Overlay.RECONCILING):
        blockers.append("open_exception")
    if Escalation.objects.filter(instance=inst, status=EscalationStatus.OPEN,
                                 **_scope()).exists():
        blockers.append("open_escalation")
    return blockers


def _closure_digest(inst: WorkflowInstance) -> str:
    last = Transition.objects.filter(instance=inst, **_scope()).order_by("-seq").first()
    return chain_digest(last.record_digest if last else GENESIS, 0, inst.public_id,
                        inst.definition_key, inst.definition_version, inst.subject_ref)


def advance(
    *, instance_ref: str, organization_ref: str, expected_version: int, to_state: str,
    evidence: Any, idempotency_key: str, purpose: str, note: str, actor_public_id: str,
    decision: policy.Decision, incident_owner_ref: str = "",
    enabled_capabilities: frozenset[str] | None = None, clock: Clock | None = None,
) -> dict[str, Any]:
    """Move to the next state (or cancel, block or close) on typed evidence, once, safely.

    A workflow whose definition needs country-pack capabilities stops moving forward when a signed
    current pack no longer switches them on (suspended, expired, withdrawn): GHE-13 T-62, DEV-160.
    Cancelling and blocking stay possible, so a person can always close it down safely."""
    _receipt(decision, actor_public_id, organization_ref)
    if to_state not in State.values:
        raise _bad("to_state")
    if not _IDEM.match(idempotency_key or ""):
        raise _bad("idempotency_key")
    now = utc_now(clock)
    with transaction.atomic():
        inst = _find(instance_ref, organization_ref)
        earlier = _seen(inst, idempotency_key)
        if earlier is not None:                       # the same request again: the first answer
            if earlier.to_state != to_state:
                raise _conflict()
            return instance_dict(inst)
        _may_commit(inst, actor_public_id, decision)
        _hold_if_broken(inst)
        if (to_state not in ("cancelled", "blocked")
                and set(inst.definition.required_capabilities) - (enabled_capabilities
                                                                  or frozenset())):
            raise ZoikoError(ErrorCode.JURISDICTION_INACTIVE)
        if to_state not in ("cancelled", "blocked"):
            _clinical_must_be_on(inst.definition)
        if to_state in OWNER_ONLY_TARGETS and actor_public_id != inst.owner_ref:
            raise ZoikoError(ErrorCode.POLICY_DENIED)  # not on the responsible person's behalf
        # GHE-08 AT11 (DEV-487): a clinical review is an attestation; where the clinic enforces
        # credentials, it needs the reviewer's checked registration in force.
        if (to_state == "clinical_reviewed"
                and not trust.credentials_allow(actor_public_id, organization_ref, clock)):
            raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["credentials"])
        if inst.entity_version != expected_version:
            raise _conflict()                          # re-read; never a blind retry
        if inst.state in TERMINAL or inst.state == State.BLOCKED:
            raise _conflict()
        path = list(inst.definition.path)
        required = EDGE_EVIDENCE.get(to_state)
        clean = check_evidence(evidence, required, now)
        if to_state == "clinical_reviewed":
            _review_names_the_output(inst, clean)
            clean = _sign_review(inst, actor_public_id, clean, now)
        text = ""
        if to_state in ("cancelled", "blocked"):
            text = _clean_note(note, low=3)
        if to_state == "blocked":
            _check_owner(incident_owner_ref)           # a named incident owner (section 04)
        elif to_state == "cancelled":
            pass
        else:
            nxt = path[path.index(inst.state) + 1]
            if to_state != nxt:
                raise _bad("to_state")                # no shortcut, no skipping a required step
            if to_state == "closed":
                blockers = _closure_blockers(inst)
                if blockers:
                    raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=blockers)
        old = inst.state
        _stale_timers(inst)
        if to_state == "blocked":
            inst.blocked_from, inst.blocked_owner_ref = old, incident_owner_ref
        inst.state = State(to_state)
        if to_state == "closed":
            inst.closed_at = now
            inst.closure_digest = _closure_digest(inst)
        inst.entity_version += 1
        inst.save()
        _append(inst, "transition", old, actor=actor_public_id, role=decision.role_code,
                purpose=purpose, evidence=clean, note=text,
                idem=idempotency_key, decision_ref=decision.decision_public_id, now=now)
        if to_state not in TERMINAL and to_state != "blocked":
            _start_timers(inst, now)
        if to_state == "cancelled":
            _tell_partners_cancelled(inst)                # WF-T27 (DEV-827)
        record(actor_ref=actor_public_id, action=f"orchestration.{to_state}",
               object_type="workflow_instance", object_ref=inst.public_id,
               outcome=AuditOutcome.ALLOWED,
               source_ref=_audit_ref(clean[0]["ref"] if clean else ""))
        return instance_dict(inst)


def resume(
    *, instance_ref: str, organization_ref: str, expected_version: int, evidence: Any,
    note: str, actor_public_id: str, decision: policy.Decision, clock: Clock | None = None,
) -> dict[str, Any]:
    """Lift a block, back to the state it was in (the named incident owner or an administrator)."""
    _receipt(decision, actor_public_id, organization_ref)
    now = utc_now(clock)
    with transaction.atomic():
        inst = _find(instance_ref, organization_ref)
        if inst.state != State.BLOCKED:
            raise _conflict()
        if actor_public_id != inst.blocked_owner_ref and decision.role_code != ADMIN_ROLE:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _hold_if_broken(inst)
        if inst.entity_version != expected_version:
            raise _conflict()
        clean = check_evidence(evidence, "block_resolution")
        text = _clean_note(note, low=3)
        inst.state = State(inst.blocked_from)
        inst.blocked_from = ""
        inst.entity_version += 1
        inst.save()
        _append(inst, "transition", "blocked", actor=actor_public_id, role=decision.role_code,
                evidence=clean, note=text, decision_ref=decision.decision_public_id, now=now)
        _start_timers(inst, now)
        record(actor_ref=actor_public_id, action="orchestration.resumed",
               object_type="workflow_instance", object_ref=inst.public_id,
               outcome=AuditOutcome.ALLOWED)
        return instance_dict(inst)


def set_overlay(
    *, instance_ref: str, organization_ref: str, expected_version: int, overlay: str, note: str,
    actor_public_id: str, decision: policy.Decision, evidence: Any = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Operational health. It never changes the state. Clearing it needs a reason and no
    escalation still waiting for a person; clearing an exception or a reconciliation also needs
    evidence of its resolution (GHE-12 WF-T54, DEV-147), not just somebody's word."""
    _receipt(decision, actor_public_id, organization_ref)
    if overlay not in Overlay.values:
        raise _bad("overlay")
    now = utc_now(clock)
    with transaction.atomic():
        inst = _find(instance_ref, organization_ref)
        _may_commit(inst, actor_public_id, decision)
        _hold_if_broken(inst)
        if inst.entity_version != expected_version:
            raise _conflict()
        if inst.state in TERMINAL:
            raise _conflict()
        if inst.overlay == overlay:
            return instance_dict(inst)
        text = _clean_note(note, low=3)
        needs_proof = overlay == Overlay.CLEAR and inst.overlay in (
            Overlay.EXCEPTION, Overlay.RECONCILING)
        clean = check_evidence(evidence, "exception_resolution" if needs_proof else None)
        if overlay == Overlay.CLEAR and Escalation.objects.filter(
                instance=inst, status=EscalationStatus.OPEN, **_scope()).exists():
            raise _conflict()                          # a person has not been reached yet
        inst.overlay = Overlay(overlay)
        inst.entity_version += 1
        inst.save()
        _append(inst, "overlay", inst.state, actor=actor_public_id, role=decision.role_code,
                evidence=clean, note=text, decision_ref=decision.decision_public_id, now=now)
        record(actor_ref=actor_public_id, action=f"orchestration.overlay_{overlay}",
               object_type="workflow_instance", object_ref=inst.public_id,
               outcome=AuditOutcome.ALLOWED)
        return instance_dict(inst)


def reassign(
    *, instance_ref: str, organization_ref: str, expected_version: int, new_owner_ref: str,
    actor_public_id: str, decision: policy.Decision, clock: Clock | None = None,
) -> dict[str, Any]:
    """A clinic administrator names a different accountable person."""
    _receipt(decision, actor_public_id, organization_ref)
    if decision.role_code != ADMIN_ROLE:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _check_owner(new_owner_ref)
    now = utc_now(clock)
    with transaction.atomic():
        inst = _find(instance_ref, organization_ref)
        _hold_if_broken(inst)
        if inst.entity_version != expected_version:
            raise _conflict()
        if inst.state in TERMINAL:
            raise _conflict()
        if inst.owner_ref == new_owner_ref:
            return instance_dict(inst)
        inst.owner_ref = new_owner_ref
        inst.entity_version += 1
        inst.save()
        WorkflowTimer.objects.filter(instance=inst, status=TimerStatus.PENDING,
                                     **_scope()).update(owner_ref=new_owner_ref)
        Escalation.objects.filter(instance=inst, status=EscalationStatus.OPEN,
                                  **_scope()).update(owner_ref=new_owner_ref)
        _append(inst, "owner", inst.state, actor=actor_public_id, role=decision.role_code,
                note=new_owner_ref, decision_ref=decision.decision_public_id, now=now)
        record(actor_ref=actor_public_id, action="orchestration.reassigned",
               object_type="workflow_instance", object_ref=inst.public_id,
               outcome=AuditOutcome.ALLOWED)
        return instance_dict(inst)


# ------------------------------------------------------------------ time running out
def fire_due_timers(*, clock: Clock | None = None, limit: int = 100) -> dict[str, int]:
    """In the CURRENT customer: check each due timer still matters, then mark the instance at risk
    and open an escalation for the named owner. Nothing here says a person was told or reached."""
    now = utc_now(clock)
    counts = {"fired": 0, "stale": 0}
    with transaction.atomic():
        due = list(WorkflowTimer.objects.select_for_update(skip_locked=True, of=("self",))
                   .filter(status=TimerStatus.PENDING, due_at__lte=now, **_scope())
                   .order_by("due_at")[:limit])
        for timer in due:
            inst = (WorkflowInstance.objects.select_for_update(of=("self",))
                    .select_related("definition").get(id=timer.instance_id))
            if inst.state != timer.watches_state or inst.state in TERMINAL:
                timer.status = TimerStatus.STALE        # the step it watched is over
                timer.save(update_fields=["status", "updated_at"])
                counts["stale"] += 1
                continue
            timer.status, timer.fired_at = TimerStatus.FIRED, now
            timer.save(update_fields=["status", "fired_at", "updated_at"])
            if inst.overlay == Overlay.CLEAR:
                inst.overlay = Overlay.AT_RISK
                inst.entity_version += 1
                inst.save()
                _append(inst, "timer", inst.state, actor="system", note=f"timer:{timer.kind}",
                        now=now)
            owner = _someone_present(timer.owner_ref or inst.owner_ref, inst,
                                     clinical=timer.kind in CLINICAL_TIMERS)
            esc = Escalation.objects.create(
                instance=inst, timer=timer, owner_ref=owner,
                created_at=now, **_scope())      # when it fired: how long it waits (DEV-486)
            if owner != (timer.owner_ref or inst.owner_ref):
                record(actor_ref="system", action="orchestration.escalation_rerouted",
                       object_type="escalation", object_ref=esc.public_id,
                       outcome=AuditOutcome.ALLOWED, details={"reason": "owner_inactive"})
            _alert_owner(esc, inst, timer.due_at, now)
            counts["fired"] += 1
    return counts


def _alert_owner(esc: Escalation, inst: WorkflowInstance, overdue_since: dt.datetime,
                 now: dt.datetime, kind: str = "workflow_overdue") -> bool:
    """GHE-18 C-04 (DEV-647): tell the named owner that the step is overdue, by an approved email
    to their verified address, in the same transaction. Fixed wording: the clinic and the date,
    never the patient or the step. The escalation stays open: an email is not a person reached
    (WF-08). Without a verified address only the staff app shows it, and the audit says so."""
    from foundation.mail import queue_email

    address = trust.verified_login_email_of_actor(esc.owner_ref) if esc.owner_ref else None
    if not address:
        record(actor_ref="system", action="orchestration.escalation_not_alerted",
               object_type="escalation", object_ref=esc.public_id,
               outcome=AuditOutcome.DENIED, reason_code="no_verified_address")
        return False
    name = trust.organization_names().get(inst.organization_ref, "") or "your clinic"
    queue_email(kind=kind, to_address=address, values={  # workflow_overdue or _stopped
        "name": name[:120], "day": overdue_since.date().isoformat(),
        "app_url": str(getattr(settings, "STAFF_APP_URL", ""))})
    esc.alerted_at, esc.alerted_ref = now, esc.owner_ref
    esc.save(update_fields=["alerted_at", "alerted_ref", "updated_at"])
    record(actor_ref="system", action="orchestration.escalation_alerted",
           object_type="escalation", object_ref=esc.public_id, outcome=AuditOutcome.ALLOWED)
    return True


# GHE-08 AT27 (DEV-681): the overdue steps only a doctor with a registration in force may act on.
CLINICAL_TIMERS = ("clinical_review_overdue", "handoff_overdue")


def _lapsed(owner_ref: str, inst: WorkflowInstance) -> bool:
    """A doctor at the workflow's clinic whose registration is no longer in force there (where the
    clinic enforces credentials, DEV-378): they may not review or accept a handoff, so a clinical
    task must not stay with them."""
    return bool(owner_ref) and trust.is_clinician_at(owner_ref, inst.organization_ref) and not (
        trust.credentials_allow(owner_ref, inst.organization_ref))


def _someone_present(owner_ref: str, inst: WorkflowInstance, *, clinical: bool = False) -> str:
    """GHE-12 WF-T26 (DEV-500): a safety obligation is never left with nobody. When the person it
    would go to has been suspended or has left, the escalation goes to the administrator who
    published the journey instead. If they are gone too it stays where it was: the hourly check on
    escalations nobody has taken still raises a platform incident (DEV-486). A clinical task also
    moves on from a doctor whose registration has lapsed (AT27, DEV-681)."""
    gone = set(trust.inactive_actors())
    if owner_ref not in gone and not (clinical and _lapsed(owner_ref, inst)):
        return owner_ref
    publisher = inst.definition.published_by_ref
    return publisher if publisher and publisher not in gone else owner_ref


def reroute_orphaned_escalations(*, clock: Clock | None = None, limit: int = 100) -> int:
    """GHE-12 WF-T42 (DEV-648): in the CURRENT customer, an open escalation whose owner has since
    been suspended or has left is moved to someone present (the same rule as when a timer fires:
    the administrator who published the journey), who is emailed (C-04). If nobody is present it
    stays where it was, and the hourly check on untaken escalations raises an incident (DEV-486).
    The workflow itself keeps its owner: only an administrator reassigns accountability.

    GHE-08 AT27 (DEV-681): an open clinical escalation (a review or handoff overdue) whose doctor's
    registration has since lapsed is taken back the same way, with reason "registration_lapsed"."""
    gone = set(trust.inactive_actors())
    now = utc_now(clock)
    moved = 0
    with transaction.atomic():
        rows = list(Escalation.objects.select_for_update(skip_locked=True, of=("self",))
                    .select_related("instance__definition", "timer")
                    .filter(Q(owner_ref__in=gone) | Q(timer__kind__in=CLINICAL_TIMERS),
                            status=EscalationStatus.OPEN, **_scope())
                    .order_by("created_at")[:limit])
        for esc in rows:
            clinical = esc.timer.kind in CLINICAL_TIMERS
            if esc.owner_ref not in gone and not (clinical and _lapsed(esc.owner_ref,
                                                                       esc.instance)):
                continue
            owner = _someone_present(esc.owner_ref, esc.instance, clinical=clinical)
            if owner == esc.owner_ref:
                continue
            reason = "owner_inactive" if esc.owner_ref in gone else "registration_lapsed"
            esc.owner_ref = owner
            esc.entity_version += 1
            esc.save()
            record(actor_ref="system", action="orchestration.escalation_rerouted",
                   object_type="escalation", object_ref=esc.public_id,
                   outcome=AuditOutcome.ALLOWED,
                   details={"reason": reason, "moved": True})
            _alert_owner(esc, esc.instance, esc.created_at, now)
            moved += 1
    return moved


PARTNER_STOPPED = "partner_stopped"


def escalate_partner_stops(*, clock: Clock | None = None, limit: int = 100) -> int:
    """GHE-12 WF-T59 (DEV-680): in the CURRENT customer, a live workflow that a partner has been
    moving (a step recorded under the partner's key) can no longer move that way once the partner
    is suspended or revoked (a contract ended, DEV-594): the partner is refused at the door. The
    patients on it are handed to a person, as for a stopped market (DEV-609): the workflow is
    marked at risk, one escalation opens for its owner (or someone present), who is emailed the
    approved workflow_partner_stopped message. The person decides (another partner, the clinic
    itself, or cancel); only they close it. Never escalated twice for this."""
    from modules.integration import api as integration

    stopped = {c["public_id"] for c in integration.list_clients()
               if c["state"] in ("suspended", "revoked")}
    if not stopped:
        return 0
    live = list(WorkflowInstance.objects.select_related("definition")
                .exclude(state__in=list(TERMINAL))
                .filter(steps__actor_ref__in=stopped, **_scope()).distinct()[:limit])
    now = utc_now(clock)
    opened = 0
    with transaction.atomic():
        for inst in live:
            if Escalation.objects.filter(instance=inst, timer__kind=PARTNER_STOPPED,
                                         status=EscalationStatus.OPEN, **_scope()).exists():
                continue
            inst = WorkflowInstance.objects.select_for_update(of=("self",)).select_related(
                "definition").get(pk=inst.pk)
            owner = _someone_present(inst.owner_ref, inst)
            timer = WorkflowTimer.objects.create(
                instance=inst, kind=PARTNER_STOPPED, watches_state=inst.state, due_at=now,
                status=TimerStatus.FIRED, fired_at=now, owner_ref=owner, **_scope())
            if inst.overlay == Overlay.CLEAR:
                inst.overlay = Overlay.AT_RISK
                inst.entity_version += 1
                inst.save()
            _append(inst, "timer", inst.state, actor="system", note=f"timer:{PARTNER_STOPPED}",
                    now=now)
            esc = Escalation.objects.create(instance=inst, timer=timer, owner_ref=owner,
                                            created_at=now, **_scope())
            record(actor_ref="system", action="orchestration.partner_stopped",
                   object_type="escalation", object_ref=esc.public_id,
                   outcome=AuditOutcome.ALLOWED)
            _alert_owner(esc, inst, now, now, kind="workflow_partner_stopped")
            opened += 1
    return opened


def fire_all_tenants(limit: int = 100) -> int:
    """For the worker: every active customer in turn. Returns how many timers fired. Open
    escalations left with someone who is no longer here are moved on first (WF-T42)."""
    total = 0
    for tenant in trust.list_tenants():
        if tenant["status"] != "active":
            continue
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            reroute_orphaned_escalations(limit=limit)
            escalate_partner_stops(limit=limit)                      # WF-T59
            total += fire_due_timers(limit=limit)["fired"]
    return total


# ------------------------------------------------------------------ an owner who has left
OWNER_LEFT = "owner_left"


def _cannot_act(actor_ref: str, organization_ref: str) -> bool:
    """Suspended, ended, no role left at this clinic, or a doctor (and nothing else) whose
    registration has lapsed where the clinic enforces it."""
    try:
        roles = {role for role, org in trust.active_roles(actor_ref) if org == organization_ref}
    except ZoikoError:
        return True
    return not roles or (roles == {"R03"}
                         and trust.registration_lapsed(actor_ref, organization_ref))


def _deputy(inst: WorkflowInstance) -> str:
    """Who takes a journey over: the administrator who published it, else another administrator
    of the clinic. Empty when there is nobody."""
    admins = trust.actors_with_role(inst.organization_ref, ADMIN_ROLE)
    publisher = inst.definition.published_by_ref
    return publisher if publisher in admins else next(iter(admins), "")


def adopt_ownerless(*, clock: Clock | None = None, limit: int = 200) -> int:
    """GHE-12 WF-T42 (DEV-618): in the CURRENT customer, a live journey is never left in the name
    of somebody who can no longer act. It moves to a deputy, with the change in its history, and
    an escalation that only a person can close. With no administrator left it stays as it was,
    flagged on the workbench. Returns how many moved."""
    now = utc_now(clock)
    moved = 0
    gone: dict[tuple[str, str], bool] = {}
    with transaction.atomic():
        running = (WorkflowInstance.objects.select_for_update(of=("self",), skip_locked=True)
                   .select_related("definition").filter(**_scope())
                   .exclude(state__in=list(TERMINAL)).order_by("created_at"))
        for inst in running:
            key = (inst.owner_ref, inst.organization_ref)
            if key not in gone:
                gone[key] = _cannot_act(*key)
            if not gone[key] or moved >= limit:
                continue
            deputy = _deputy(inst)
            if not deputy or deputy == inst.owner_ref or not replay(inst)["ok"]:
                continue                        # a broken history waits for a person (WF-T32)
            if inst.blocked_owner_ref == inst.owner_ref:
                inst.blocked_owner_ref = deputy
            inst.owner_ref = deputy
            inst.entity_version += 1
            inst.save()
            WorkflowTimer.objects.filter(instance=inst, status=TimerStatus.PENDING,
                                         **_scope()).update(owner_ref=deputy)
            Escalation.objects.filter(instance=inst, status=EscalationStatus.OPEN,
                                      **_scope()).update(owner_ref=deputy)
            _append(inst, "owner", inst.state, actor="system", note=deputy, now=now)
            esc = _hand_to_owner(inst, OWNER_LEFT, now)
            record(actor_ref="system", action="orchestration.owner_left",
                   object_type="escalation", object_ref=esc.public_id,
                   outcome=AuditOutcome.ALLOWED)
            moved += 1
    return moved


def adopt_all_tenants() -> int:
    """For the worker: every active clinic's customer in turn."""
    total = 0
    for tenant in trust.list_tenants():
        if tenant["status"] != "active" or tenant["type"] == "platform":
            continue
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            total += adopt_ownerless()
    return total


# ------------------------------------------------------------------ a market switched off
MARKET_OFF = "market_off"


def hand_over_stopped(allowed: frozenset[str], *, clock: Clock | None = None,
                      limit: int = 200) -> int:
    """GHE-13 T-62 (DEV-609): in the CURRENT customer, a running journey that needs something the
    market no longer allows cannot move forward, so it goes to a person: the accountable owner, as
    an escalation that only a person can close. Once per switching off; when the market allows it
    again the mark is cleared, so a later switching off asks again. Returns how many were handed
    over."""
    now = utc_now(clock)
    handed = 0
    with transaction.atomic():
        running = (WorkflowInstance.objects.select_for_update(of=("self",), skip_locked=True)
                   .select_related("definition").filter(**_scope())
                   .exclude(state__in=[*TERMINAL, State.BLOCKED])   # blocked has an owner already
                   .exclude(definition__required_capabilities=[]).order_by("created_at"))
        marked = set(WorkflowTimer.objects.filter(
            kind=MARKET_OFF, status=TimerStatus.FIRED, **_scope()
        ).values_list("instance_id", flat=True))
        for inst in running:
            stopped = set(inst.definition.required_capabilities) - allowed
            if not stopped:
                if inst.id in marked:
                    WorkflowTimer.objects.filter(
                        instance=inst, kind=MARKET_OFF, **_scope()
                    ).update(status=TimerStatus.STALE, updated_at=now)
                continue
            if inst.id in marked or handed >= limit:
                continue
            esc = _hand_to_owner(inst, MARKET_OFF, now)
            record(actor_ref="system", action="orchestration.stopped_by_market",
                   object_type="escalation", object_ref=esc.public_id,
                   outcome=AuditOutcome.ALLOWED,
                   details={"capabilities": ",".join(sorted(stopped))})
            handed += 1
    return handed


def _hand_to_owner(inst: WorkflowInstance, why: str, now: dt.datetime,
                   *, at_risk: bool = True) -> Escalation:
    """An escalation for the accountable person that no deadline caused: `why` is its kind.
    `at_risk` also marks the journey, which changes its version."""
    owner = _someone_present(inst.owner_ref, inst)
    timer = WorkflowTimer.objects.create(
        instance=inst, kind=why, watches_state=inst.state, due_at=now,
        status=TimerStatus.FIRED, fired_at=now, owner_ref=inst.owner_ref, **_scope())
    if at_risk and inst.overlay == Overlay.CLEAR:
        inst.overlay = Overlay.AT_RISK
        inst.entity_version += 1
        inst.save()
        _append(inst, "timer", inst.state, actor="system", note=f"timer:{why}", now=now)
    return Escalation.objects.create(
        instance=inst, timer=timer, owner_ref=owner, created_at=now, **_scope())


RETIRED = "retired"


def hand_over_retired(definition_ref: str, *, clock: Clock | None = None) -> int:
    """GHE-12 WF-T59 (DEV-611): a retired journey starts nothing new, and what is still running on
    it goes to its owner to finish or hand over. Called with the retirement, in one transaction."""
    now = utc_now(clock)
    handed = 0
    with transaction.atomic():
        running = (WorkflowInstance.objects.select_for_update(of=("self",))
                   .select_related("definition")
                   .filter(definition__public_id=definition_ref, **_scope())
                   .exclude(state__in=[*TERMINAL, State.BLOCKED]))
        for inst in running:
            if WorkflowTimer.objects.filter(instance=inst, kind=RETIRED, **_scope()).exists():
                continue
            # The work carries on as before (WF-T05): nothing about the journey changes.
            esc = _hand_to_owner(inst, RETIRED, now, at_risk=False)
            record(actor_ref="system", action="orchestration.stopped_by_retirement",
                   object_type="escalation", object_ref=esc.public_id,
                   outcome=AuditOutcome.ALLOWED)
            handed += 1
    return handed


def hand_over_all_tenants() -> int:
    """For the worker. The market is read before each customer's own transaction."""
    total = 0
    for tenant in trust.list_tenants():
        if tenant["status"] != "active" or tenant["type"] == "platform":
            continue
        ctx = trust.context_for(tenant["public_id"])
        allowed = jurisdiction.customer_capabilities(ctx.tenant_id)
        with tenant_transaction(ctx):
            total += hand_over_stopped(allowed)
    return total


def record_escalation(
    *, escalation_ref: str, organization_ref: str, reached: bool, note: str,
    fallback_owner_ref: str, actor_public_id: str, decision: policy.Decision,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """A PERSON says whether a human was reached and took ownership. Only "reached" closes it; an
    unsuccessful try is counted and may hand the escalation to a fallback person (WF-08)."""
    _receipt(decision, actor_public_id, organization_ref)
    _clean_note(note, low=3)                      # a person must say who was reached, and how
    now = utc_now(clock)
    with transaction.atomic():
        esc = (Escalation.objects.select_for_update(of=("self",)).select_related("instance")
               .filter(public_id=escalation_ref, instance__organization_ref=organization_ref,
                       **_scope()).first())
        if esc is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if actor_public_id != esc.owner_ref and decision.role_code != ADMIN_ROLE:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        if esc.status != EscalationStatus.OPEN:
            return escalation_dict(esc)                 # already settled
        if reached:
            esc.status, esc.closed_by_ref, esc.closed_at = (
                EscalationStatus.REACHED, actor_public_id, now)
        else:
            esc.attempts += 1
            if fallback_owner_ref:
                _check_owner(fallback_owner_ref)
                esc.owner_ref = fallback_owner_ref
        esc.entity_version += 1
        esc.save()
        if not reached and fallback_owner_ref and esc.alerted_ref != fallback_owner_ref:
            # C-04 (DEV-647): the fallback person is told too, once
            _alert_owner(esc, esc.instance, esc.created_at, now)
        if not reached and esc.attempts >= RAISE_AFTER_TRIES and esc.raised_at is None:
            _raise_to_admins(esc, now)                                       # TC29
        record(actor_ref=actor_public_id,
               action="orchestration.escalation_reached" if reached
               else "orchestration.escalation_not_reached",
               object_type="escalation", object_ref=esc.public_id, outcome=AuditOutcome.ALLOWED)
        return escalation_dict(esc)


RAISE_AFTER_TRIES = 2


def _raise_to_admins(esc: Escalation, now: dt.datetime) -> bool:
    """GHE-16 TC29 (DEV-662): when the owner and then the backup person could not be reached (two
    unsuccessful tries), the clinic's administrators are told, once, by an approved email to their
    confirmed addresses: the clinic and the date, nothing about the patient. The escalation stays
    open with its owner; a person still has to say someone was reached. With no confirmed address
    the audit says so, and the hourly check on untaken escalations still raises an incident."""
    from foundation.mail import queue_email

    inst = esc.instance
    addresses = trust.verified_emails_for_role(inst.organization_ref, ADMIN_ROLE)
    if not addresses:
        record(actor_ref="system", action="orchestration.escalation_not_raised",
               object_type="escalation", object_ref=esc.public_id,
               outcome=AuditOutcome.DENIED, reason_code="no_verified_address")
        return False
    name = trust.organization_names().get(inst.organization_ref, "") or "your clinic"
    for address in addresses:
        queue_email(kind="workflow_unreachable", to_address=address, values={
            "name": name[:120], "day": esc.created_at.date().isoformat(),
            "app_url": str(getattr(settings, "STAFF_APP_URL", ""))})
    esc.raised_at = now
    esc.save(update_fields=["raised_at", "updated_at"])
    record(actor_ref="system", action="orchestration.escalation_raised",
           object_type="escalation", object_ref=esc.public_id, outcome=AuditOutcome.ALLOWED)
    return True


def escalation_dict(e: Escalation) -> dict[str, Any]:
    return {
        "public_id": e.public_id, "instance": e.instance.public_id, "owner": e.owner_ref,
        "status": e.status, "attempts": e.attempts,
        "reason": e.timer.kind, "subject": e.instance.subject_ref,
        "created_at": e.created_at.isoformat(),
        "alerted_at": e.alerted_at.isoformat() if e.alerted_at else None,
        "raised_at": e.raised_at.isoformat() if e.raised_at else None,
        "closed_at": e.closed_at.isoformat() if e.closed_at else None,
    }


# ------------------------------------------------------------------ lists
def list_instances(organization_ref: str, *, workbench: bool = False, state: str | None = None,
                   limit: int = 100) -> list[dict[str, Any]]:
    rows = WorkflowInstance.objects.select_related("definition").filter(
        organization_ref=organization_ref, **_scope())
    if state:
        if state not in State.values:
            raise _bad("state")
        rows = rows.filter(state=state)
    gone = trust.inactive_actors()
    if workbench:        # the exception workbench: anything that needs a person (WF-15)
        waiting = Escalation.objects.filter(
            status=EscalationStatus.OPEN, **_scope()).values_list("instance_id", flat=True)
        rows = rows.exclude(state__in=list(TERMINAL)).filter(
            ~Q(overlay=Overlay.CLEAR) | Q(state=State.BLOCKED) | Q(id__in=waiting)
            | Q(owner_ref__in=gone))
    out = [instance_dict(r) for r in rows.order_by("-created_at")[: min(limit, 200)]]
    for item in out:      # WF-T42: a live workflow whose owner can no longer act says so
        item["owner_inactive"] = item["owner"] in gone and item["state"] not in TERMINAL
    return out


def ownerless_count(organization_ref: str) -> int:
    """Live workflows whose accountable owner has been deactivated and so cannot move them (GHE-12
    WF-T42, DEV-154). An administrator can still reassign them."""
    gone = trust.inactive_actors()
    if not gone:
        return 0
    return WorkflowInstance.objects.filter(
        organization_ref=organization_ref, owner_ref__in=gone, **_scope()
    ).exclude(state__in=list(TERMINAL)).count()


def list_escalations(organization_ref: str, open_only: bool = True) -> list[dict[str, Any]]:
    rows = Escalation.objects.select_related("instance", "timer").filter(
        instance__organization_ref=organization_ref, **_scope())
    if open_only:
        rows = rows.filter(status=EscalationStatus.OPEN)
    return [escalation_dict(e) for e in rows.order_by("created_at")[:200]]
