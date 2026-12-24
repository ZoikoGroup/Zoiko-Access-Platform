"""Workflows whose stored history no longer checks out (GHE-12 WF-T33, DEV-497).

WF-T33: "Evidence proof is tampered after storage." Every step of a workflow is chained (each
carries the hash of the one before), the database refuses editing a step, and a workflow whose
history no longer agrees with itself is frozen: it cannot move on (WF-T32). What was missing is
that nobody was told: the freeze is found only when someone next tries to move it, and that
refusal rolls back, so it cannot raise anything itself.

The worker job re-checks every live workflow in every customer and opens one platform incident,
marked as touching patient safety, while any fails, naming only how many and what kind of problem
(history, state, overlay, owner, version). Never a subject, patient or clinic. Nothing is repaired
here: a person looks first.
"""
from __future__ import annotations

from collections import Counter

from foundation.cell_context import tenant_transaction
from foundation.timeutil import Clock
from modules.trust import api as trust

from .engine import TERMINAL, _scope, replay
from .models import (
    Escalation,
    EscalationStatus,
    TimerStatus,
    WorkflowInstance,
    WorkflowTimer,
)

CHECK_EVERY_SECONDS = 60 * 60
MAX_PER_CUSTOMER = 2000
INCIDENT_TITLE = "Workflow history failed its integrity check"


def broken_here() -> Counter[str]:
    """In the CURRENT customer: live workflows whose history fails, counted by problem."""
    found: Counter[str] = Counter()
    rows = (WorkflowInstance.objects.select_related("definition").filter(**_scope())
            .exclude(state__in=list(TERMINAL)).order_by("created_at")[:MAX_PER_CUSTOMER])
    for inst in rows:
        result = replay(inst)
        if not result["ok"]:
            found["workflows"] += 1
            for problem in result["problems"]:
                found[problem] += 1
    return found


def waiting_here() -> dict[str, int]:
    """In the CURRENT customer: the timers running and the escalations nobody has taken (GHE-12
    WF-T58, DEV-748). A restored copy must have the same, each with its original due time, so the
    next sweep still fires what was overdue instead of forgetting it."""
    scope = _scope()
    return {
        "timers_running": WorkflowTimer.objects.filter(
            status=TimerStatus.PENDING, **scope).count(),
        "escalations_open": Escalation.objects.filter(
            status=EscalationStatus.OPEN, **scope).count(),
    }


def check(clock: Clock | None = None) -> int:
    """The worker job: one platform incident while any live workflow fails its check. Returns how
    many workflows failed."""
    total: Counter[str] = Counter()
    customers = 0
    for tenant in trust.list_tenants():
        if tenant["status"] != "active" or tenant["type"] == "platform":
            continue
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            found = broken_here()
        if found:
            total += found
            customers += 1
    failed = total.pop("workflows", 0)
    if failed:
        kinds = ", ".join(f"{k} {v}" for k, v in sorted(total.items()))
        trust.open_platform_incident(
            title=INCIDENT_TITLE,
            details=(f"{failed} live workflow(s) in {customers} customer(s) no longer agree with "
                     f"their stored history ({kinds}). They are frozen and cannot move until a "
                     "person has looked: compare the history with the audit trail before any "
                     "repair."),
            safety_impact=True, clock=clock)
    return failed
