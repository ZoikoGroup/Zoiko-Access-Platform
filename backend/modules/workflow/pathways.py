"""Pathways: workflows a clinic administrator defines and staff run by hand, on the ONE workflow
engine (GHE-12; DEV-370 merged the former `orchestration` module into this one).

A pathway definition is the universal administrative states in order (section 04). Its instances,
steps, timers and exceptions live in the same tables as the product's own journeys (booking,
referral, waiting list), are fired by the same timer job and show on the same Exceptions page.

The rules that matter, each with the spec section it comes from:

* A published definition NEVER changes. A change is a new version; running instances stay on the
  version they started with (WF-02, WF-12). Only a clinic administrator (R13) writes definitions,
  and one that passes a clinical-review or handoff state cannot be published, or move, while the
  clinical switch is off (WFL-06, WF-T07).
* A step moves forward only to the NEXT state of the definition, and only with evidence of the right
  kind. Transport receipts, read receipts, elapsed time, payment or a silent partner are refused by
  name: they are the "disallowed shortcuts".
* Every move names the version it expects to find (compare-and-swap, WF-04). A stale version is a
  conflict to re-read, never retried blindly. A repeated idempotency key returns the first answer.
* Only the instance's accountable owner (or a clinic administrator) may move it.
* Health (clear / at risk / exception / reconciling) is a separate overlay, never a shortcut
  through the states (WF-03).
* Closing needs the closure predicate (WF-07): at the last step before "closed", no exception or
  reconciling overlay, no escalation still waiting for a person. "Closed" does not mean treated.
* A timer running out marks the instance at risk and opens an escalation (an exception with a
  named owner). Only a person recording that a human was reached closes it (WF-08).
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

from foundation.cell_context import require_context
from foundation.chain import GENESIS, chain_digest, verify_chain
from foundation.errors import ErrorCode, ZoikoError
from foundation.outbox import emit
from foundation.timeutil import UTC, Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.jurisdiction.api import CAPABILITIES
from modules.policy import api as policy
from modules.trust import api as trust

from .models import (
    ExceptionStatus,
    InstanceStatus,
    Overlay,
    PathwayDefinition,
    PathwayStatus,
    TimerStatus,
    WorkflowException,
    WorkflowInstance,
    WorkflowTimer,
    WorkflowTransition,
)

WRITE = "write:workflow"
READ = "read:workflow"
MANAGING_ROLES = frozenset({"R13"})
STAFF_ROLES = frozenset({"R04", "R13"})
ADMIN_ROLE = "R13"
ESCALATION = "escalation"                  # the exception kind a pathway timer opens

# ------------------------------------------------------------------ the universal states
ORDER = ("requested", "validated", "accepted", "in_progress", "output_available",
         "clinical_reviewed", "handoff_acknowledged", "closed")
STATES = ORDER + ("cancelled", "blocked")
OMISSIBLE = frozenset({"clinical_reviewed", "handoff_acknowledged"})   # each with its own evidence
CLINICAL = OMISSIBLE
TERMINAL = frozenset({"closed", "cancelled"})
# A review or a handoff is the responsible person's own act: an administrator may not enter it on
# their behalf (GHE-12 WF-T53).
OWNER_ONLY_TARGETS = frozenset({"clinical_reviewed", "handoff_acknowledged"})
TIMER_KINDS = ("partner_response_overdue", "clinical_review_overdue", "handoff_overdue")
MAX_TIMERS = 6
_KEY = re.compile(r"^[a-z][a-z0-9-]{2,62}$")
_JOURNEY = re.compile(r"^[a-z][a-z0-9_]{1,62}$")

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
_REF = re.compile(r"^[A-Za-z0-9._:-]{4,64}$")
_SUBJECT = re.compile(r"^[A-Za-z0-9_-]{4,40}$")
_IDEM = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
SOURCE_SKEW = dt.timedelta(minutes=5)     # clocks at a source may run a little ahead of ours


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


# ================================================================== definitions
def check_path(path: Any) -> list[str]:
    """A path is the universal states in order. Only the review and handoff states may be left out;
    everything else is mandatory, so no definition can skip evidence the spec insists on."""
    if not isinstance(path, list) or any(not isinstance(s, str) for s in path):
        raise _bad("path")
    if len(set(path)) != len(path) or any(s not in ORDER for s in path):
        raise _bad("path")
    required = [s for s in ORDER if s not in OMISSIBLE]
    if any(s not in path for s in required):
        raise _bad("path")
    if path != [s for s in ORDER if s in path]:           # in the universal order
        raise _bad("path")
    return list(path)


def check_timers(policies: Any, path: list[str]) -> list[dict[str, Any]]:
    """No universal deadline exists (GHE-12 section 06): each timer states its own minutes."""
    if policies in (None, []):
        return []
    if not isinstance(policies, list) or len(policies) > MAX_TIMERS:
        raise _bad("timer_policies")
    clean = []
    for item in policies:
        if not isinstance(item, dict) or set(item) != {"state", "kind", "after_minutes"}:
            raise _bad("timer_policies")
        minutes = item["after_minutes"]
        if (item["state"] not in path or item["state"] == "closed"
                or item["kind"] not in TIMER_KINDS or isinstance(minutes, bool)
                or not isinstance(minutes, int) or not 1 <= minutes <= 525_600):
            raise _bad("timer_policies")
        clean.append({"state": item["state"], "kind": item["kind"], "after_minutes": minutes})
    return sorted(clean, key=lambda t: (ORDER.index(t["state"]), t["kind"]))


def check_capabilities(value: Any) -> list[str]:
    """Which country-pack capabilities a definition needs: a list of known names, each once."""
    if value is None:
        return []
    if (not isinstance(value, list) or len(value) > len(CAPABILITIES)
            or any(not isinstance(v, str) or v not in CAPABILITIES for v in value)
            or len(set(value)) != len(value)):
        raise _bad("required_capabilities")
    return sorted(value)


def fingerprint(key: str, version: int, journey: str, path: list[str],
                policies: list[dict[str, Any]], capabilities: list[str] | None = None) -> str:
    body: dict[str, Any] = {"key": key, "version": version, "journey": journey, "path": path,
                            "timers": policies}
    if capabilities:               # only when set, so older definitions keep their fingerprint
        body["capabilities"] = capabilities
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
                          ).hexdigest()


def definition_dict(d: PathwayDefinition) -> dict[str, Any]:
    return {
        "public_id": d.public_id, "key": d.key, "version": d.version, "journey": d.journey,
        "path": list(d.path), "timer_policies": list(d.timer_policies), "status": d.status,
        "required_capabilities": list(d.required_capabilities),
        "content_hash": d.content_hash, "created_at": d.created_at.isoformat(),
        "clinical": bool(set(d.path) & CLINICAL),
    }


def _managed(decision: policy.Decision, actor: str, org: str | None) -> None:
    policy.check_receipt(decision, actor_public_id=actor, operation=WRITE,
                         organization_public_id=org)
    if decision.role_code not in MANAGING_ROLES:
        raise ZoikoError(ErrorCode.POLICY_DENIED)


def _own_definition(ref: str) -> PathwayDefinition:
    found = PathwayDefinition.objects.select_for_update().filter(
        public_id=ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


def _audit(actor: str, action: str, kind: str, ref: str) -> None:
    record(actor_ref=actor, action=f"workflow.{action}", object_type=kind, object_ref=ref,
           outcome=AuditOutcome.ALLOWED)


def create_definition(
    *, key: str, journey: str, path: Any, timer_policies: Any, actor_public_id: str,
    decision: policy.Decision, organization_ref: str | None, required_capabilities: Any = None,
) -> dict[str, Any]:
    _managed(decision, actor_public_id, organization_ref)
    needs = check_capabilities(required_capabilities)
    if not _KEY.match(key or ""):
        raise _bad("key")
    if not _JOURNEY.match(journey or ""):
        raise _bad("journey")
    clean_path = check_path(path)
    policies = check_timers(timer_policies, clean_path)
    with transaction.atomic():
        if PathwayDefinition.objects.filter(key=key, **_scope()).exists():
            raise _conflict()
        row = PathwayDefinition(
            key=key, version=1, journey=journey, path=clean_path, timer_policies=policies,
            required_capabilities=needs, created_by_ref=actor_public_id,
            content_hash=fingerprint(key, 1, journey, clean_path, policies, needs), **_scope())
        row.save()
        _audit(actor_public_id, "definition_created", "workflow_definition", row.public_id)
        return definition_dict(row)


def edit_definition(
    *, definition_ref: str, path: Any, timer_policies: Any, actor_public_id: str,
    decision: policy.Decision, organization_ref: str | None, required_capabilities: Any = None,
) -> dict[str, Any]:
    """Only a draft can change; a published definition is frozen."""
    _managed(decision, actor_public_id, organization_ref)
    needs = check_capabilities(required_capabilities)
    clean_path = check_path(path)
    policies = check_timers(timer_policies, clean_path)
    with transaction.atomic():
        row = _own_definition(definition_ref)
        if row.status != PathwayStatus.DRAFT:
            raise _conflict()
        row.path, row.timer_policies, row.required_capabilities = clean_path, policies, needs
        row.content_hash = fingerprint(row.key, row.version, row.journey, clean_path, policies,
                                       needs)
        row.entity_version += 1
        row.save(update_fields=["path", "timer_policies", "required_capabilities", "content_hash",
                                "entity_version", "updated_at"])
        _audit(actor_public_id, "definition_edited", "workflow_definition", row.public_id)
        return definition_dict(row)


def publish_definition(
    *, definition_ref: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    _managed(decision, actor_public_id, organization_ref)
    with transaction.atomic():
        row = _own_definition(definition_ref)
        if row.status == PathwayStatus.PUBLISHED:
            return definition_dict(row)                      # repeating it is harmless
        if row.status != PathwayStatus.DRAFT:
            raise _conflict()
        if set(row.path) & CLINICAL and not getattr(settings, "WORKFLOW_CLINICAL_ENABLED", False):
            raise ZoikoError(ErrorCode.POLICY_DENIED)         # clinical pathways stay off
        row.status = PathwayStatus.PUBLISHED
        row.published_by_ref = actor_public_id
        row.entity_version += 1
        row.save(update_fields=["status", "published_by_ref", "entity_version", "updated_at"])
        _audit(actor_public_id, "definition_published", "workflow_definition", row.public_id)
        return definition_dict(row)


def new_version(
    *, definition_ref: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """A change to a published definition: a new draft version. Running instances stay put."""
    _managed(decision, actor_public_id, organization_ref)
    with transaction.atomic():
        old = _own_definition(definition_ref)
        if old.status not in (PathwayStatus.PUBLISHED, PathwayStatus.RETIRED):
            raise _conflict()
        latest = PathwayDefinition.objects.filter(key=old.key, **_scope()).order_by(
            "-version").first()
        if latest is None or latest.status == PathwayStatus.DRAFT:
            raise _conflict()                                # one draft at a time
        row = PathwayDefinition(
            key=old.key, version=latest.version + 1, journey=old.journey, path=old.path,
            timer_policies=old.timer_policies, required_capabilities=old.required_capabilities,
            created_by_ref=actor_public_id, **_scope())
        row.content_hash = fingerprint(row.key, row.version, row.journey, row.path,
                                       row.timer_policies, list(row.required_capabilities))
        row.save()
        _audit(actor_public_id, "definition_versioned", "workflow_definition", row.public_id)
        return definition_dict(row)


def retire_definition(
    *, definition_ref: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """No new instances start on it. Running ones carry on and stay readable."""
    _managed(decision, actor_public_id, organization_ref)
    with transaction.atomic():
        row = _own_definition(definition_ref)
        if row.status == PathwayStatus.RETIRED:
            return definition_dict(row)
        if row.status != PathwayStatus.PUBLISHED:
            raise _conflict()
        row.status = PathwayStatus.RETIRED
        row.entity_version += 1
        row.save(update_fields=["status", "entity_version", "updated_at"])
        _audit(actor_public_id, "definition_retired", "workflow_definition", row.public_id)
        return definition_dict(row)


def list_definitions() -> list[dict[str, Any]]:
    rows = PathwayDefinition.objects.filter(**_scope()).order_by("key", "-version")
    return [definition_dict(r) for r in rows]


# ================================================================== evidence
def _source_time(value: Any, now: dt.datetime) -> str:
    """When the evidence came into being at its source (GHE-12 WF-T31, DEV-225): an instant with
    its offset, never in the future beyond a small clock skew."""
    if not isinstance(value, str):
        raise _bad("evidence")
    try:
        at = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise _bad("evidence") from None
    if at.tzinfo is None or at > now + SOURCE_SKEW:
        raise _bad("evidence")
    return at.astimezone(UTC).isoformat()


def check_evidence(items: Any, required: str | None, now: dt.datetime | None = None
                   ) -> list[dict[str, str]]:
    """Typed, small, and never a transport receipt. `required` must be present."""
    if items is None:
        items = []
    if not isinstance(items, list) or len(items) > MAX_EVIDENCE:
        raise _bad("evidence")
    clean: list[dict[str, str]] = []
    for item in items:
        if (not isinstance(item, dict) or not {"kind", "ref"} <= set(item)
                or set(item) - {"kind", "ref", "at"}):
            raise _bad("evidence")
        kind, ref = item["kind"], item["ref"]
        if (not isinstance(kind, str) or kind in REFUSED_KINDS or kind not in ALLOWED_KINDS
                or not isinstance(ref, str) or not _REF.match(ref)):
            raise _bad("evidence")
        entry = {"kind": kind, "ref": ref}
        if "at" in item:
            entry["at"] = _source_time(item["at"], now or utc_now())
        clean.append(entry)
    if required and not any(e["kind"] == required for e in clean):
        raise _bad("evidence")
    return clean


# ================================================================== the chain of steps
def _parts(row: WorkflowTransition) -> list[Any]:
    return [row.instance.public_id, row.transition, row.from_state, row.to_state,
            row.overlay_after, row.actor_ref, json.dumps(row.evidence, sort_keys=True), row.note,
            row.definition_version, row.occurred_at.isoformat()]


def _append(
    inst: WorkflowInstance, kind: str, from_state: str, *, actor: str, role: str = "",
    purpose: str = "", evidence: list[dict[str, str]] | None = None, note: str = "",
    idem: str = "", decision_ref: str = "", now: dt.datetime,
) -> WorkflowTransition:
    last = WorkflowTransition.objects.filter(instance=inst, **_scope()).order_by("-seq").first()
    seq = last.seq + 1 if last else 1
    prev = last.record_digest if last else GENESIS
    row = WorkflowTransition(
        instance=inst, seq=seq, transition=kind, from_state=from_state, to_state=inst.state,
        overlay_after=inst.overlay, actor_ref=actor,
        actor_kind="system" if actor == "system" else "staff", role_code=role,
        purpose=purpose[:32], evidence=evidence or [], note=note, idempotency_key=idem,
        definition_version=_version(inst), policy_digest=policy.POLICY_DIGEST,
        decision_ref=decision_ref, occurred_at=now, prev_digest=prev, record_digest="",
        **_scope())
    row.record_digest = chain_digest(prev, seq, *_parts(row))
    try:
        with transaction.atomic():
            row.save()
    except IntegrityError:
        raise _conflict() from None
    # In the same transaction as the step (GHE-12 WF-T43, DEV-153). References only.
    emit(event_type="workflow.changed.v1", aggregate_type="workflow", aggregate_ref=inst.public_id,
         payload={"instance_ref": inst.public_id, "kind": kind, "state": inst.state,
                  "overlay": inst.overlay},
         ordering_key=inst.public_id)
    return row


def _version(inst: WorkflowInstance) -> int:
    return inst.pathway.version if inst.pathway is not None else 0


def _path_of(inst: WorkflowInstance) -> PathwayDefinition:
    """The pathway an instance runs on (every instance found here has one)."""
    if inst.pathway is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return inst.pathway


def _steps(inst: WorkflowInstance) -> list[WorkflowTransition]:
    return list(WorkflowTransition.objects.select_related("instance").filter(
        instance=inst, **_scope()).order_by("seq"))


def replay(inst: WorkflowInstance) -> dict[str, Any]:
    """Rebuild what the instance should look like from its history alone and compare (WF-14).
    Every step changes the version by exactly one, so the version must equal the number of steps."""
    rows = _steps(inst)
    intact, bad = verify_chain(rows, _parts)
    problems = [] if intact else ["history"]
    if rows:
        last = rows[-1]
        if last.to_state != inst.state:
            problems.append("state")
        if last.overlay_after != inst.overlay:
            problems.append("overlay")
        owners = [r.note for r in rows if r.transition == "owner"]
        if owners and owners[-1] != inst.owner_ref:
            problems.append("owner")
        if len(rows) != inst.entity_version:
            problems.append("version")
    else:
        problems.append("history")
    return {"ok": not problems, "problems": problems, "first_bad_step": bad, "steps": len(rows)}


def _hold_if_broken(inst: WorkflowInstance) -> None:
    """A workflow whose history no longer agrees with itself is frozen until a person looks
    (WF-T32, WF-T33)."""
    if not replay(inst)["ok"]:
        raise ZoikoError(ErrorCode.HOLD_ACTIVE)


def history(instance_ref: str, organization_ref: str) -> dict[str, Any]:
    inst = _find(instance_ref, organization_ref, lock=False)
    rows = _steps(inst)
    ok, bad = verify_chain(rows, _parts)
    return {
        "instance": instance_dict(inst), "chain_ok": ok, "bad_seq": bad,
        "replay": replay(inst),
        "steps": [{
            "seq": r.seq, "kind": r.transition, "from_state": r.from_state,
            "to_state": r.to_state, "overlay": r.overlay_after, "actor": r.actor_ref,
            "role": r.role_code, "evidence": r.evidence, "note": r.note,
            "occurred_at": r.occurred_at.isoformat(),
            # WF-T31: evidence that happened at its source before we processed it (delivered late)
            "late_evidence": [e for e in r.evidence if e.get("at")
                              and dt.datetime.fromisoformat(e["at"]) < r.occurred_at],
            "definition_version": r.definition_version, "decision": r.decision_ref}
            for r in rows],
    }


# ================================================================== looking things up
def _pathways() -> Any:
    return WorkflowInstance.objects.select_related("pathway").filter(
        pathway__isnull=False, **_scope())


def _find(ref: str, organization_ref: str, *, lock: bool = True) -> WorkflowInstance:
    query = _pathways()
    if lock:
        query = query.select_for_update(of=("self",))
    found = query.filter(public_id=ref, organization_ref=organization_ref).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


def _open_escalations(inst: WorkflowInstance) -> Any:
    return WorkflowException.objects.filter(
        instance=inst, kind=ESCALATION, status=ExceptionStatus.OPEN, **_scope())


def instance_dict(inst: WorkflowInstance) -> dict[str, Any]:
    timers = WorkflowTimer.objects.filter(
        instance=inst, status=TimerStatus.PENDING, **_scope()).order_by("deadline_at")
    pathway = _path_of(inst)
    return {
        "public_id": inst.public_id, "definition": inst.pathway_key,
        "definition_version": pathway.version, "journey": pathway.journey,
        "subject_ref": inst.subject_ref, "organization_ref": inst.organization_ref,
        "state": inst.state, "overlay": inst.overlay, "owner": inst.owner_ref,
        "version": inst.entity_version, "created_at": inst.created_at.isoformat(),
        "closed_at": (inst.completed_at.isoformat()
                      if inst.completed_at and inst.state == "closed" else None),
        "closure_digest": inst.closure_digest, "blocked_owner": inst.blocked_owner_ref,
        "open_escalations": _open_escalations(inst).count(),
        "timers": [{"kind": t.kind, "due_at": t.deadline_at.isoformat(), "watches": t.state_name}
                   for t in timers],
        "path": list(pathway.path),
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


# ================================================================== timers
def _clinical_must_be_on(definition: PathwayDefinition) -> None:
    """GHE-12 WF-T07: the clinical switch is checked every time a clinical path runs."""
    on = getattr(settings, "WORKFLOW_CLINICAL_ENABLED", False)
    if set(definition.path) & CLINICAL and not on:
        raise ZoikoError(ErrorCode.POLICY_DENIED)


def _stale_timers(inst: WorkflowInstance) -> None:
    WorkflowTimer.objects.filter(
        instance=inst, status=TimerStatus.PENDING, **_scope()).update(
            status=TimerStatus.CANCELLED)


def _start_timers(inst: WorkflowInstance, now: dt.datetime) -> None:
    """Deadlines are absolute UTC instants: a clock change can never move one (WF-T40)."""
    for item in _path_of(inst).timer_policies:
        if item["state"] == inst.state:
            WorkflowTimer.objects.create(
                instance=inst, name=item["kind"], kind=item["kind"], state_name=inst.state,
                deadline_at=now + dt.timedelta(minutes=item["after_minutes"]), zone="UTC",
                owner_ref=inst.owner_ref, **_scope())


def fire_one(timer: WorkflowTimer, inst: WorkflowInstance, now: dt.datetime) -> bool:
    """Called by the one timer job for a pathway's timer (the caller holds the lock). Returns True
    when it fired: the instance is marked at risk and an escalation opens for the named owner.
    Nothing here says a person was told or reached."""
    if inst.state != timer.state_name or inst.state in TERMINAL:
        timer.status = TimerStatus.CANCELLED              # the step it watched is over
        timer.save(update_fields=["status", "updated_at"])
        return False
    timer.status, timer.fired_at = TimerStatus.FIRED, now
    timer.save(update_fields=["status", "fired_at", "updated_at"])
    if inst.overlay == Overlay.CLEAR:
        inst.overlay = Overlay.AT_RISK
        inst.entity_version += 1
        inst.save()
        _append(inst, "timer", inst.state, actor="system", note=f"timer:{timer.kind}", now=now)
    WorkflowException.objects.create(
        instance=inst, kind=ESCALATION, detail=timer.kind, raised_at=now,
        owner_ref=timer.owner_ref or inst.owner_ref, **_scope())
    return True


def fire_due_timers(*, clock: Clock | None = None, limit: int = 100) -> dict[str, int]:
    """In the CURRENT customer: run the one timer job and say what it did to pathways."""
    from .engine import fire_timers

    counts = fire_timers(clock=clock, limit=limit)
    return {"fired": counts["pathway_fired"], "stale": counts["pathway_stale"]}


# ================================================================== starting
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
            earlier = _pathways().filter(start_key=idempotency_key).first()
            if earlier is not None:
                if earlier.start_digest != digest or earlier.organization_ref != organization_ref:
                    raise _conflict()
                return {**instance_dict(earlier), "replayed": True}
        definition = (PathwayDefinition.objects.filter(
            key=definition_key, status=PathwayStatus.PUBLISHED, **_scope())
            .order_by("-version").first())
        if definition is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        _clinical_must_be_on(definition)
        # GHE-12 WF-T01 (DEV-156): a definition that needs country-pack capabilities starts only
        # where a signed, current pack switches every one of them on. No answer means no.
        if set(definition.required_capabilities) - (enabled_capabilities or frozenset()):
            raise ZoikoError(ErrorCode.JURISDICTION_INACTIVE)
        inst = WorkflowInstance(
            pathway=definition, pathway_key=definition.key, organization_ref=organization_ref,
            subject_ref=subject_ref, owner_ref=owner_ref, state="requested",
            overlay=Overlay.CLEAR, start_key=idempotency_key,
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
        _audit(actor_public_id, "requested", "workflow_instance", inst.public_id)
        return {**instance_dict(inst), "replayed": False}


# ================================================================== moving
def _seen(inst: WorkflowInstance, idem: str) -> WorkflowTransition | None:
    if not idem:
        return None
    return WorkflowTransition.objects.filter(
        instance=inst, idempotency_key=idem, **_scope()).first()


def _closure_blockers(inst: WorkflowInstance) -> list[str]:
    path = list(_path_of(inst).path)
    blockers = []
    if inst.state != path[-2]:
        blockers.append("not_at_last_step")
    if inst.overlay in (Overlay.EXCEPTION, Overlay.RECONCILING):
        blockers.append("open_exception")
    if _open_escalations(inst).exists():
        blockers.append("open_escalation")
    return blockers


def _closure_digest(inst: WorkflowInstance) -> str:
    last = WorkflowTransition.objects.filter(instance=inst, **_scope()).order_by("-seq").first()
    return chain_digest(last.record_digest if last else GENESIS, 0, inst.public_id,
                        inst.pathway_key, _version(inst), inst.subject_ref)


def _set_state(inst: WorkflowInstance, state: str, now: dt.datetime) -> None:
    """The state, and the engine's running/completed/cancelled status that goes with it."""
    inst.state = state
    if state == "closed":
        inst.status, inst.completed_at = InstanceStatus.COMPLETED, now
        inst.closure_digest = _closure_digest(inst)
    elif state == "cancelled":
        inst.status, inst.completed_at = InstanceStatus.CANCELLED, now


def advance(
    *, instance_ref: str, organization_ref: str, expected_version: int, to_state: str,
    evidence: Any, idempotency_key: str, purpose: str, note: str, actor_public_id: str,
    decision: policy.Decision, incident_owner_ref: str = "",
    enabled_capabilities: frozenset[str] | None = None, clock: Clock | None = None,
) -> dict[str, Any]:
    """Move to the next state (or cancel, block or close) on typed evidence, once, safely.

    A workflow whose definition needs country-pack capabilities stops moving forward when a signed
    current pack no longer switches them on (GHE-13 T-62, DEV-160). Cancelling and blocking stay
    possible, so a person can always close it down safely."""
    _receipt(decision, actor_public_id, organization_ref)
    if to_state not in STATES or to_state == "requested":
        raise _bad("to_state")
    if not _IDEM.match(idempotency_key or ""):
        raise _bad("idempotency_key")
    now = utc_now(clock)
    with transaction.atomic():
        inst = _find(instance_ref, organization_ref)
        pathway = _path_of(inst)
        earlier = _seen(inst, idempotency_key)
        if earlier is not None:                       # the same request again: the first answer
            if earlier.to_state != to_state:
                raise _conflict()
            return instance_dict(inst)
        _may_commit(inst, actor_public_id, decision)
        _hold_if_broken(inst)
        if (to_state not in ("cancelled", "blocked")
                and set(pathway.required_capabilities) - (enabled_capabilities
                                                          or frozenset())):
            raise ZoikoError(ErrorCode.JURISDICTION_INACTIVE)
        if to_state not in ("cancelled", "blocked"):
            _clinical_must_be_on(pathway)
        if to_state in OWNER_ONLY_TARGETS and actor_public_id != inst.owner_ref:
            raise ZoikoError(ErrorCode.POLICY_DENIED)  # not on the responsible person's behalf
        if inst.entity_version != expected_version:
            raise _conflict()                          # re-read; never a blind retry
        if inst.state in TERMINAL or inst.state == "blocked":
            raise _conflict()
        path = list(pathway.path)
        clean = check_evidence(evidence, EDGE_EVIDENCE.get(to_state), now)
        text = ""
        if to_state in ("cancelled", "blocked"):
            text = _clean_note(note, low=3)
        if to_state == "blocked":
            _check_owner(incident_owner_ref)           # a named incident owner (section 04)
        elif to_state != "cancelled":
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
        _set_state(inst, to_state, now)
        inst.entity_version += 1
        inst.save()
        _append(inst, "transition", old, actor=actor_public_id, role=decision.role_code,
                purpose=purpose, evidence=clean, note=text,
                idem=idempotency_key, decision_ref=decision.decision_public_id, now=now)
        if to_state not in TERMINAL and to_state != "blocked":
            _start_timers(inst, now)
        _audit(actor_public_id, to_state, "workflow_instance", inst.public_id)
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
        if inst.state != "blocked":
            raise _conflict()
        if actor_public_id != inst.blocked_owner_ref and decision.role_code != ADMIN_ROLE:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _hold_if_broken(inst)
        if inst.entity_version != expected_version:
            raise _conflict()
        clean = check_evidence(evidence, "block_resolution")
        text = _clean_note(note, low=3)
        inst.state = inst.blocked_from
        inst.blocked_from = ""
        inst.entity_version += 1
        inst.save()
        _append(inst, "transition", "blocked", actor=actor_public_id, role=decision.role_code,
                evidence=clean, note=text, decision_ref=decision.decision_public_id, now=now)
        _start_timers(inst, now)
        _audit(actor_public_id, "resumed", "workflow_instance", inst.public_id)
        return instance_dict(inst)


def set_overlay(
    *, instance_ref: str, organization_ref: str, expected_version: int, overlay: str, note: str,
    actor_public_id: str, decision: policy.Decision, evidence: Any = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Operational health. It never changes the state. Clearing it needs a reason and no
    escalation still waiting for a person; clearing an exception or a reconciliation also needs
    evidence of its resolution (GHE-12 WF-T54, DEV-147)."""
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
        if overlay == Overlay.CLEAR and _open_escalations(inst).exists():
            raise _conflict()                          # a person has not been reached yet
        inst.overlay = Overlay(overlay)
        inst.entity_version += 1
        inst.save()
        _append(inst, "overlay", inst.state, actor=actor_public_id, role=decision.role_code,
                evidence=clean, note=text, decision_ref=decision.decision_public_id, now=now)
        _audit(actor_public_id, f"overlay_{overlay}", "workflow_instance", inst.public_id)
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
        _open_escalations(inst).update(owner_ref=new_owner_ref)
        _append(inst, "owner", inst.state, actor=actor_public_id, role=decision.role_code,
                note=new_owner_ref, decision_ref=decision.decision_public_id, now=now)
        _audit(actor_public_id, "reassigned", "workflow_instance", inst.public_id)
        return instance_dict(inst)


# ================================================================== escalations
def escalation_dict(e: WorkflowException) -> dict[str, Any]:
    return {
        "public_id": e.public_id, "instance": e.instance.public_id, "owner": e.owner_ref,
        "status": "open" if e.status == ExceptionStatus.OPEN else "reached",
        "attempts": e.attempts, "created_at": e.raised_at.isoformat(),
        "closed_at": e.resolved_at.isoformat() if e.resolved_at else None,
    }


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
        esc = (WorkflowException.objects.select_for_update(of=("self",))
               .select_related("instance")
               .filter(public_id=escalation_ref, kind=ESCALATION,
                       instance__organization_ref=organization_ref, **_scope()).first())
        if esc is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if actor_public_id != esc.owner_ref and decision.role_code != ADMIN_ROLE:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        if esc.status != ExceptionStatus.OPEN:
            return escalation_dict(esc)                 # already settled
        if reached:
            esc.status, esc.resolved_by_ref, esc.resolved_at = (
                ExceptionStatus.RESOLVED, actor_public_id, now)
        else:
            esc.attempts += 1
            if fallback_owner_ref:
                _check_owner(fallback_owner_ref)
                esc.owner_ref = fallback_owner_ref
        esc.entity_version += 1
        esc.save()
        _audit(actor_public_id, "escalation_reached" if reached else "escalation_not_reached",
               "escalation", esc.public_id)
        return escalation_dict(esc)


# ================================================================== lists
def list_instances(organization_ref: str, *, workbench: bool = False, state: str | None = None,
                   limit: int = 100) -> list[dict[str, Any]]:
    rows = _pathways().filter(organization_ref=organization_ref)
    if state:
        if state not in STATES:
            raise _bad("state")
        rows = rows.filter(state=state)
    gone = trust.inactive_actors()
    if workbench:        # the exception workbench: anything that needs a person (WF-15)
        waiting = WorkflowException.objects.filter(
            kind=ESCALATION, status=ExceptionStatus.OPEN, **_scope()
        ).values_list("instance_id", flat=True)
        rows = rows.exclude(state__in=list(TERMINAL)).filter(
            ~Q(overlay=Overlay.CLEAR) | Q(state="blocked") | Q(id__in=waiting)
            | Q(owner_ref__in=gone))
    out = [instance_dict(r) for r in rows.order_by("-created_at")[: min(limit, 200)]]
    for item in out:      # WF-T42: a live workflow whose owner can no longer act says so
        item["owner_inactive"] = item["owner"] in gone and item["state"] not in TERMINAL
    return out


def ownerless_count(organization_ref: str) -> int:
    """Live workflows whose accountable owner has been deactivated (GHE-12 WF-T42, DEV-154)."""
    gone = trust.inactive_actors()
    if not gone:
        return 0
    return _pathways().filter(organization_ref=organization_ref, owner_ref__in=gone).exclude(
        state__in=list(TERMINAL)).count()


def list_escalations(organization_ref: str, open_only: bool = True) -> list[dict[str, Any]]:
    rows = WorkflowException.objects.select_related("instance").filter(
        kind=ESCALATION, instance__organization_ref=organization_ref, **_scope())
    if open_only:
        rows = rows.filter(status=ExceptionStatus.OPEN)
    return [escalation_dict(e) for e in rows.order_by("raised_at")[:200]]
