"""Partner updates for the workflow engine (GHE-12 WF-T29, WF-T44, WF-T45, WF-T47; DEV-499).

A partner sends a signed message (integration, WF-08). Only a key the clinic allowed
"partner.workflow." messages gets this far; anything else is held at the door. The checked
message reaches the engine through the outbox, and here it is checked again for what it MEANS:

  partner.workflow.progress.v1         {"workflow": <id>, "state": "accepted" | "in_progress" |
                                        "output_available"}
      moves the workflow forward to that state, one state at a time, each step recorded with the
      partner's message as its evidence and the partner's key as who did it. Never a clinical
      review, handoff, closing or cancelling: those stay with people.
  partner.workflow.outcome_unknown.v1  {"workflow": <id>}
      the partner cannot say what happened (a timeout, a lost reply): health "reconciling", which
      blocks closing until a person clears it with evidence (WF-T45).

The same message delivered twice moves nothing twice: the door keeps one per delivery id, the
outbox's inbox runs each consumer once per event, and every step carries an idempotency key made
from the message (WF-T44). A message the engine refuses (unknown workflow, a state a partner may
not set, a finished, blocked or frozen workflow) is HELD for a person with the reason, never
retried for ever (WF-T47).

Source versions (GHE-13 T-37, DEV-746): a message may carry "source_version", a whole number that
only goes up in the partner's own system. The workflow keeps the newest one it has used. A message
naming an older version, or the same one again, is HELD ("workflow_source_old"): a late, out-of-
order message never undoes what a newer one (or a person's clinical correction) already did. Once
a partner has named versions for a workflow, a message with none is held too
("workflow_source_missing"). Messages that never carry one behave as before.
"""
from __future__ import annotations

import re
from typing import Any

from django.db import transaction

from foundation.dispatch import subscribe, subscriptions
from foundation.outbox import PublishedEvent
from foundation.timeutil import utc_now
from modules.integration import api as integration

from .engine import _scope, mark_reconciling, move_on_record
from .models import WorkflowInstance

CONSUMER = "orchestration.partner_updates"
PROGRESS = "partner.workflow.progress.v1"
UNKNOWN = "partner.workflow.outcome_unknown.v1"
PARTNER_STATES = ("accepted", "in_progress", "output_available")
_ID = re.compile(r"^[A-Za-z0-9_-]{8,40}$")
MAX_SOURCE_VERSION = 2_147_483_647


def apply(message: dict[str, Any]) -> str:
    """Use one partner message. Returns "" when it was used, else why it was not."""
    data, kind = message["data"], message["type"]
    ref = data.get("workflow")
    if kind not in (PROGRESS, UNKNOWN) or not isinstance(ref, str) or not _ID.match(ref):
        return "workflow_unreadable"
    if (set(data) - {"workflow", "state", "source_version"}
            or (kind == PROGRESS) != ("state" in data)):
        return "workflow_unreadable"
    version = data.get("source_version")
    if "source_version" in data and (
            isinstance(version, bool) or not isinstance(version, int)
            or not 1 <= version <= MAX_SOURCE_VERSION):
        return "workflow_unreadable"
    if kind == PROGRESS and data["state"] not in PARTNER_STATES:
        return "workflow_state_refused"
    now = utc_now()
    with transaction.atomic():
        inst = (WorkflowInstance.objects.select_related("definition")
                .select_for_update(of=("self",)).filter(public_id=ref, **_scope()).first())
        if inst is None:
            return "workflow_not_found"
        if version is None and inst.source_version:
            return "workflow_source_missing"
        if version is not None and version <= inst.source_version:
            return "workflow_source_old"
        if kind == UNKNOWN:
            if inst.state in ("closed", "cancelled"):
                return "workflow_finished"
            mark_reconciling(inst, message["message_ref"], actor=message["client_ref"], now=now)
        else:
            moved, why = move_on_record(
                inst, data["state"], message["message_ref"], actor=message["client_ref"],
                idem_prefix=f"partner.{message['message_ref']}", at=None, note="", now=now)
            if moved is None:
                return f"workflow_{why}"[:32]
        if version is not None:
            WorkflowInstance.objects.filter(pk=inst.pk).update(source_version=version)
        return ""


def on_partner_message(event: PublishedEvent) -> None:
    ref = str(event.payload.get("message_ref", ""))
    message = integration.workflow_message(ref)
    if message is None:
        return                                     # held since, or not one: nothing to do
    why = apply(message)
    if why:
        integration.hold_workflow_message(ref, why)


def register() -> None:
    if not any(s.consumer == CONSUMER for s in subscriptions()):
        subscribe(CONSUMER, "integration.partner_workflow.", on_partner_message)
