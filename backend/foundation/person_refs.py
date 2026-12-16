"""Moving a patient's records from one patient record to another, and back (merge and unmerge,
DEV-365, from the maruthi branch).

Many modules keep a `person_ref` (the patient's public id) on their rows. Trust cannot import those
modules, so each one registers the model it owns here at start-up, and trust drives the move.

Rules:
* Only rows of the bound customer are touched, and only rows that still point at the patient the
  move starts from.
* A row that cannot move because it would break a uniqueness rule (the other record already has the
  same booking-type row, say) is left where it is and reported, never forced.
* The ids of the rows that moved are returned so the caller can journal them: unmerge moves back
  exactly those rows, and nothing created later.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import F, Model
from django.utils import timezone

_holders: dict[str, Any] = {}      # label -> the model class (it has `objects` and `person_ref`)
_kept: dict[str, Any] = {}         # label -> a model whose rows a merge never moves (only counted)


def register(label: str, model: type[Model]) -> None:
    """Called once at start-up by a module whose model has a `person_ref` field."""
    _holders[label] = model


def keep(label: str, model: type[Model]) -> None:
    """Called at start-up by a module whose patient rows must NOT move in a merge (clinical records,
    bills, consent choices and the like): a merge only counts them, so a reviewer knows."""
    _kept[label] = model


def holders() -> dict[str, Any]:
    return dict(_holders)


def kept() -> dict[str, Any]:
    return dict(_kept)


def count_kept(*, person_ref: str, scope: dict[str, Any]) -> int:
    """How many rows of the never-moved kinds belong to this patient."""
    return sum(model.objects.filter(person_ref=person_ref, **scope).count()
               for model in _kept.values())


# System notices and the disclosure log are not records a person has to re-check.
_NOT_REPAIRED = ("comms.Notification", "comms.ContactFallback", "evidence.Disclosure")


def added_since(*, person_ref: str, since: Any, moved: Iterable[tuple[str, str]],
                scope: dict[str, Any]) -> dict[str, int]:
    """How many rows of each kind were made for this patient from `since` on, leaving out the ones
    a merge itself moved. After an unmerge these may belong to either person (AT-12)."""
    moved_here = {pk for _, pk in moved}
    found: dict[str, int] = {}
    for label, model in sorted({**_holders, **_kept}.items()):
        if label in _NOT_REPAIRED or not any(f.name == "created_at" for f in model._meta.fields):
            continue
        rows = model.objects.filter(person_ref=person_ref, created_at__gte=since, **scope)
        count = sum(1 for pk in rows.values_list("pk", flat=True) if str(pk) not in moved_here)
        if count:
            found[label] = count
    return found


def _move_one(model: Any, pk: Any, scope: dict[str, Any], src: str, dst: str) -> bool:
    try:
        with transaction.atomic():
            changed = model.objects.filter(pk=pk, person_ref=src, **scope).update(
                person_ref=dst, entity_version=F("entity_version") + 1,
                updated_at=timezone.now())
    except IntegrityError:
        return False
    return bool(changed)


def repoint(*, src: str, dst: str, scope: dict[str, Any]) -> tuple[list[tuple[str, str]], int]:
    """Move every registered row from patient `src` to patient `dst`. Returns the (model label,
    row id) pairs that moved and how many were left behind."""
    moved: list[tuple[str, str]] = []
    left = 0
    for label, model in sorted(_holders.items()):
        for pk in list(model.objects.filter(person_ref=src, **scope).values_list("pk", flat=True)):
            if _move_one(model, pk, scope, src, dst):
                moved.append((label, str(pk)))
            else:
                left += 1
    return moved, left


def restore(
    *, items: Iterable[tuple[str, str]], src: str, dst: str, scope: dict[str, Any]
) -> tuple[int, int]:
    """Move exactly these rows back from `src` to `dst`. A row that has since gone elsewhere or
    cannot move is left. Returns (moved back, left)."""
    back = left = 0
    for label, pk in items:
        model = _holders.get(label)
        if model is None or not _move_one(model, pk, scope, src, dst):
            left += 1
        else:
            back += 1
    return back, left
