"""Care plans (DEV-386): goals a doctor sets for a patient and tasks a named person owns.

Only a doctor with a care link (the caller checks) changes the goals; each change is a new
version and the earlier one is kept. Clinic staff and the task's owner change a task's status; a
patient may mark their own tasks done. Overdue tasks are counted for the Dashboard.
"""
from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from typing import Any

from django.db import transaction

from foundation.cell_context import require_context
from foundation.crypto import CryptoError, decrypt, encrypt
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .models import CarePlan, CarePlanVersion, CareTask, PlanStatus, TaskStatus

MAX_GOALS = 12
MAX_TASKS = 40


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def _words(value: Any, field: str, low: int, high: int) -> str:
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not low <= len(text) <= high:
        raise _bad(field)
    return text


def _goals(value: Any) -> list[str]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_GOALS:
        raise _bad("goals")
    return [_words(g, "goals", 3, 300) for g in value]


def _seal(plan: CarePlan, goals: list[str], version: int) -> str:
    return encrypt(json.dumps(goals), tenant_id=plan.tenant_id,
                   context=f"careplan:{plan.public_id}:v{version}")


def _open(plan: CarePlan, sealed: str, version: int) -> list[str]:
    try:
        return list(json.loads(decrypt(sealed, tenant_id=plan.tenant_id,
                                       context=f"careplan:{plan.public_id}:v{version}")))
    except (CryptoError, ValueError):
        return []


def _audit(actor: str, action: str, ref: str) -> None:
    record(actor_ref=actor, action=f"careplan.{action}", object_type="care_plan",
           object_ref=ref, outcome=AuditOutcome.ALLOWED)


def task_dict(t: CareTask, today: dt.date) -> dict[str, Any]:
    return {"id": t.public_id, "title": t.title, "owner_kind": t.owner_kind,
            "owner": t.owner_ref, "due_on": t.due_on.isoformat() if t.due_on else None,
            "status": t.status, "overdue": bool(t.status == TaskStatus.OPEN and t.due_on
                                                and t.due_on < today),
            "done_at": t.done_at.isoformat() if t.done_at else None}


def plan_dict(p: CarePlan, *, history: bool = False) -> dict[str, Any]:
    today = utc_now().date()
    out: dict[str, Any] = {
        "id": p.public_id, "person": p.person_ref, "title": p.title, "version": p.version,
        "status": p.status, "goals": _open(p, p.goals_enc, p.version),
        "created_by": p.created_by_ref, "changed_by": p.changed_by_ref,
        "updated_at": p.updated_at.isoformat(),
        "tasks": [task_dict(t, today) for t in p.tasks.filter(**_scope()).order_by(
            "status", "due_on", "created_at")]}
    if history:
        out["earlier"] = [{"version": v.version, "goals": _open(p, v.goals_enc, v.version),
                           "changed_by": v.changed_by_ref, "at": v.created_at.isoformat()}
                          for v in p.versions.filter(**_scope()).order_by("-version")]
    return out


def create(*, person_ref: str, organization_ref: str, title: Any, goals: Any, by: str
           ) -> dict[str, Any]:
    clean = _goals(goals)
    with transaction.atomic():
        p = CarePlan(person_ref=person_ref, organization_ref=organization_ref,
                     title=_words(title, "title", 3, 120), goals_enc="", created_by_ref=by,
                     changed_by_ref=by, **_scope())
        p.goals_enc = _seal(p, clean, 1)
        p.save()
        _audit(by, "created", p.public_id)
        return plan_dict(p)


def _own(plan_ref: str, *, lock: bool = True) -> CarePlan:
    rows = CarePlan.objects.select_for_update() if lock else CarePlan.objects
    found = rows.filter(public_id=plan_ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


def person_of(plan_ref: str) -> str:
    return _own(plan_ref, lock=False).person_ref


def change_goals(*, plan_ref: str, goals: Any, expected_version: Any, by: str
                 ) -> dict[str, Any]:
    """A new version of the goals. The earlier version is kept. Stale versions are refused."""
    clean = _goals(goals)
    with transaction.atomic():
        p = _own(plan_ref)
        if p.status != PlanStatus.ACTIVE:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if expected_version != p.version:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["version"])
        CarePlanVersion.objects.create(plan=p, version=p.version, goals_enc=p.goals_enc,
                                       changed_by_ref=p.changed_by_ref, **_scope())
        p.version += 1
        p.goals_enc = _seal(p, clean, p.version)
        p.changed_by_ref = by
        p.entity_version += 1
        p.save()
        _audit(by, "goals_changed", p.public_id)
        return plan_dict(p, history=True)


def close(*, plan_ref: str, by: str) -> dict[str, Any]:
    with transaction.atomic():
        p = _own(plan_ref)
        p.status, p.changed_by_ref = PlanStatus.CLOSED, by
        p.entity_version += 1
        p.save()
        _audit(by, "closed", p.public_id)
        return plan_dict(p)


def add_task(*, plan_ref: str, title: Any, owner_kind: Any, owner_ref: Any, due_on: Any,
             by: str) -> dict[str, Any]:
    if owner_kind not in ("staff", "patient"):
        raise _bad("owner_kind")
    if owner_kind == "staff" and not isinstance(owner_ref, str):
        raise _bad("owner")
    day = None
    if due_on not in (None, ""):
        try:
            day = dt.date.fromisoformat(str(due_on))
        except ValueError:
            raise _bad("due_on") from None
    with transaction.atomic():
        p = _own(plan_ref)
        if p.status != PlanStatus.ACTIVE or p.tasks.filter(**_scope()).count() >= MAX_TASKS:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        t = CareTask.objects.create(
            plan=p, title=_words(title, "title", 3, 160), owner_kind=owner_kind,
            owner_ref=owner_ref if owner_kind == "staff" else "", due_on=day, **_scope())
        _audit(by, "task_added", p.public_id)
        return task_dict(t, utc_now().date())


def set_task(*, task_ref: str, status: Any, by: str, as_patient: bool = False,
             clock: Clock | None = None) -> dict[str, Any]:
    """Mark a task done or no longer needed. A patient may only mark their own task done."""
    if status not in (TaskStatus.DONE, TaskStatus.CANCELLED, TaskStatus.OPEN):
        raise _bad("status")
    with transaction.atomic():
        t = CareTask.objects.select_for_update().select_related("plan").filter(
            public_id=task_ref, **_scope()).first()
        if t is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if as_patient and (t.owner_kind != "patient" or status != TaskStatus.DONE):
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        t.status = status
        t.done_by_ref, t.done_at = (by, utc_now(clock)) if status == TaskStatus.DONE else ("", None)
        t.entity_version += 1
        t.save()
        _audit(by, f"task_{status}", t.plan.public_id)
        return task_dict(t, utc_now(clock).date())


def task_person(task_ref: str) -> str:
    t = CareTask.objects.select_related("plan").filter(public_id=task_ref, **_scope()).first()
    if t is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return t.plan.person_ref


def for_person(person_ref: str) -> list[dict[str, Any]]:
    rows = CarePlan.objects.filter(person_ref=person_ref, **_scope()).order_by("-created_at")
    return [plan_dict(p, history=True) for p in rows[:20]]


def for_people(person_refs: list[str]) -> list[dict[str, Any]]:
    rows = CarePlan.objects.filter(person_ref__in=person_refs, status=PlanStatus.ACTIVE,
                                   **_scope()).order_by("-created_at")
    return [plan_dict(p) for p in rows[:20]]


def overdue_count(organization_ref: str, clock: Clock | None = None) -> int:
    return CareTask.objects.filter(
        plan__organization_ref=organization_ref, plan__status=PlanStatus.ACTIVE,
        status=TaskStatus.OPEN, due_on__lt=utc_now(clock).date(), **_scope()).count()


def release_tasks(works_at: Callable[[str, str], bool]) -> int:
    """Open tasks owned by a staff member who no longer works at the plan's clinic lose the name, so
    somebody else is given them (DEV-588)."""
    moved = 0
    with transaction.atomic():
        for t in CareTask.objects.select_for_update().select_related("plan").filter(
                owner_kind="staff", status=TaskStatus.OPEN, plan__status=PlanStatus.ACTIVE,
                **_scope()).exclude(owner_ref=""):
            if works_at(t.owner_ref, t.plan.organization_ref):
                continue
            t.owner_ref = ""
            t.entity_version += 1
            t.save(update_fields=["owner_ref", "entity_version", "updated_at"])
            _audit("system", "task_unowned", t.plan.public_id)
            moved += 1
    return moved


def unowned_tasks(organization_ref: str) -> list[dict[str, str]]:
    """Open staff tasks with nobody named. No titles: they are clinical."""
    rows = CareTask.objects.filter(
        owner_kind="staff", owner_ref="", status=TaskStatus.OPEN, plan__status=PlanStatus.ACTIVE,
        plan__organization_ref=organization_ref, **_scope()).order_by("due_on", "created_at")
    return [{"who": "", "when": t.due_on.isoformat() if t.due_on else ""} for t in rows[:200]]


def assign_task(*, task_ref: str, owner_ref: Any, allowed: list[str], by: str) -> dict[str, Any]:
    """Give an open staff task to a named colleague."""
    if owner_ref not in allowed:
        raise _bad("owner")
    with transaction.atomic():
        t = CareTask.objects.select_for_update().select_related("plan").filter(
            public_id=task_ref, **_scope()).first()
        if t is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if t.owner_kind != "staff" or t.status != TaskStatus.OPEN:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        t.owner_ref = owner_ref
        t.entity_version += 1
        t.save(update_fields=["owner_ref", "entity_version", "updated_at"])
        _audit(by, "task_assigned", t.plan.public_id)
        return task_dict(t, utc_now().date())
