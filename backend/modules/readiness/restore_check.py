"""What a restored copy must still have before anyone calls it recoverable (GHE-15 D-02, D-09;
DEV-478).

D-02: "Restore copy lacks decryption key -> Exercise fails rather than claiming recoverability."
Every encrypted value is stored as `zf1:<key id>:...`. `key_ids_in_use()` reads which key ids the
data needs, from every text column of every customer table whatever the column is called, and
`missing_keys()` names the ones this environment does not hold. A restore that needs a key it does
not have fails the drill, even when every row came back.

D-09: "DR restore drill passes infrastructure but queue state missing -> Exercise fails
clinical/workflow readiness." The work still to do lives in the database: events not yet
published, emails, texts and push messages not yet sent, and the clinics' open work.
`queue_state()` counts them. The drill takes the counts from the live database when the backup is
made, and `queue_differences()` names whatever the restored copy lost or gained.

C-09: "Restored workflow differs from source evidence -> Reconciliation blocks closure and flags
safety event." `workflows_disagreeing()` counts the bound customer's live workflows whose restored
state no longer agrees with their stored, chained history (DEV-497's replay). Such a workflow
cannot move, closing included; the drill fails on any, and after a real restore
`manage.py check_workflow_history` raises the safety incident at once instead of at the next
hourly check (DEV-624).

Call these with a customer bound (tenant_transaction). They only read; they never decrypt a value
and never return one.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from django.apps import apps
from django.db import models
from django.db.models import Count, F, Func, Value

from foundation import crypto
from foundation.cell_context import require_context
from foundation.models import (
    CellScopedModel,
    MailState,
    OutboxEvent,
    OutboxState,
    QueuedEmail,
    QueuedPush,
    QueuedText,
)
from modules.orchestration import api as orchestration
from modules.workflow import api as workflow

TOKEN_START = f"{crypto.PREFIX}:"
WAITING = (MailState.QUEUED, MailState.SENDING, MailState.HELD)   # not sent yet, and not given up


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _text_columns(model: type[models.Model]) -> list[str]:
    shortest = len(TOKEN_START) + 2
    return [f.attname for f in model._meta.concrete_fields
            if isinstance(f, (models.CharField, models.TextField))
            and not (isinstance(f, models.CharField) and (f.max_length or 0) < shortest)]


def key_ids_in_use() -> dict[str, int]:
    """Key id -> how many stored values of the bound customer need it."""
    found: Counter[str] = Counter()
    scope = _scope()
    for model in apps.get_models():
        if not issubclass(model, CellScopedModel) or model._meta.proxy:
            continue
        for column in _text_columns(model):
            rows = (model._base_manager.filter(**{f"{column}__startswith": TOKEN_START}, **scope)
                    .annotate(zf_key_in_use=Func(F(column), Value(":"), Value(2),
                                                 function="split_part",
                                                 output_field=models.CharField()))
                    .values("zf_key_in_use").annotate(n=Count("pk")).order_by())
            for row in rows:
                found[str(row["zf_key_in_use"])] += int(row["n"])
    return dict(found)


def missing_keys(in_use: dict[str, int]) -> list[str]:
    """The key ids the data needs that this environment cannot decrypt with."""
    try:
        held = crypto.known_key_ids()
    except crypto.CryptoError:                # no usable keys at all: every id is missing
        held = frozenset()
    return sorted(key for key in in_use if key not in held)


def queue_state() -> dict[str, int]:
    """The bound customer's work still to do."""
    scope = _scope()
    return {
        "events_unpublished": OutboxEvent.objects.filter(
            state=OutboxState.PENDING, **scope).count(),
        "events_quarantined": OutboxEvent.objects.filter(
            state=OutboxState.QUARANTINED, **scope).count(),
        "emails_waiting": QueuedEmail.objects.filter(state__in=WAITING, **scope).count(),
        "texts_waiting": QueuedText.objects.filter(state__in=WAITING, **scope).count(),
        "pushes_waiting": QueuedPush.objects.filter(state__in=WAITING, **scope).count(),
        "open_work": workflow.open_count(),
        # WF-T58 (DEV-748): a running timer, an unanswered escalation and care handed on but not
        # yet accepted all live in the database and must come back with it.
        **orchestration.integrity.waiting_here(),
        "handoffs_waiting": workflow.handoffs_waiting_count(),
    }


def queue_differences(at_backup: dict[str, int], restored: dict[str, int]) -> list[str]:
    """Plain words for each count the restored copy does not match."""
    return [f"{name}: {at_backup.get(name, 0)} at backup, {restored.get(name, 0)} restored"
            for name in sorted(set(at_backup) | set(restored))
            if at_backup.get(name, 0) != restored.get(name, 0)]


def permission_state() -> dict[str, int]:
    """AT-32 (DEV-756): the bound customer's role grants and logins, in force and withdrawn."""
    from modules.trust import api as trust

    return trust.permission_counts()


def policy_fingerprint() -> str:
    """AT-32 (DEV-756): one value for the access rules in force and every country pack that has
    been signed. Finds the platform tenant itself; "" when there is none (a fresh install)."""
    import hashlib

    from foundation.cell_context import tenant_transaction
    from modules.jurisdiction import api as jurisdiction
    from modules.policy import api as policy
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    packs = ""
    if platform is not None:
        with tenant_transaction(trust.context_for(platform["public_id"])):
            packs = jurisdiction.signed_fingerprint()
    return hashlib.sha256(f"{policy.POLICY_DIGEST}|{packs}".encode()).hexdigest()


def permission_regressions(live: dict[str, int], restored: dict[str, int]) -> list[str]:
    """AT-32: what a restored copy gives back that the live system had taken away. A grant
    withdrawn or a login stopped since the copy was made would show as fewer withdrawn here and
    more in force; a restore must never be able to revert to obsolete permissions."""
    found = []
    if restored.get("grants_withdrawn", 0) < live.get("grants_withdrawn", 0):
        n = live["grants_withdrawn"] - restored.get("grants_withdrawn", 0)
        found.append(f"{n} role grant(s) withdrawn on the live system are in force again")
    if restored.get("logins_stopped", 0) < live.get("logins_stopped", 0):
        n = live["logins_stopped"] - restored.get("logins_stopped", 0)
        found.append(f"{n} suspended or closed login(s) are active again")
    if restored.get("grants_in_force", 0) > live.get("grants_in_force", 0):
        found.append("the restored copy holds more role grants in force than the live system")
    return found


def policy_problem(live: str, restored: str) -> list[str]:
    """AT-32: the restored copy must replay the same access rules and signed packs."""
    return [] if live == restored else [
        "the access rules or signed country packs differ from the live system"]


def evidence_failing() -> int:
    """D-06 (DEV-745): the bound customer's stored files that no longer match their recorded hash
    (each is marked an integrity exception)."""
    from . import evidence_check

    return evidence_check.check_here()[1]


def workflows_disagreeing() -> int:
    """The bound customer's live workflows whose state no longer agrees with their history."""
    return int(orchestration.integrity.broken_here().get("workflows", 0))
