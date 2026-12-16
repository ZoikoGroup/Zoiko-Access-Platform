"""Who is this request for? One cell + one tenant, carried to the database.

CellContext        the cell and tenant of the current request.
build_context      makes one from a verified token's tenant (cell comes from deployment config).
tenant_transaction opens a database transaction and tells PostgreSQL which cell/tenant it is for.
                   Row-level security policies (see rls.py) then hide every other tenant's rows.

The values are set with set_config(..., is_local=true): they last for ONE transaction only, so a
pooled connection can never carry one request's tenant into the next request.

A refusal to act for another cell is also counted (DEV-635, GHE-18 AT-22): by where it happened
and the cell that was claimed, nothing else. `report_refused()` hands the counts to the reporter
trust registers, which audits them locally; it is called after each request and by a worker job,
never inside the refused work's own transaction (that one is rolled back).
"""
from __future__ import annotations

import re
import threading
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from django.conf import settings
from django.db import connection, transaction

from .errors import ErrorCode, ZoikoError

_CELL_ID = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,31}$")

# ------------------------------------------------------------------ refused cross-cell work
_lock = threading.Lock()
_refused: Counter[tuple[str, str]] = Counter()
_reporter: list[Callable[[dict[tuple[str, str], int]], object]] = []
MAX_KINDS = 50        # distinct (where, cell) pairs kept between reports; more are summed up


def _note_refused(where: str, claimed: object) -> None:
    cell = claimed if isinstance(claimed, str) and _CELL_ID.match(claimed) else "unreadable"
    with _lock:
        if (where, cell) not in _refused and len(_refused) >= MAX_KINDS:
            cell = "many"
        _refused[(where, cell)] += 1


def set_refusal_reporter(reporter: Callable[[dict[tuple[str, str], int]], object]) -> None:
    """The one function that audits refused cross-cell work (registered by trust)."""
    _reporter[:] = [reporter]


def pending_refused() -> dict[tuple[str, str], int]:
    with _lock:
        return dict(_refused)


def reset_refused() -> None:
    """For tests only: forget what was refused (one test's refusals must not reach another)."""
    with _lock:
        _refused.clear()


def report_refused() -> int:
    """Hand the refusals since the last call to the reporter; returns how many. Never raises:
    when the reporter fails or is missing, the counts are kept for the next call."""
    with _lock:
        counts = dict(_refused)
        _refused.clear()
    if not counts:
        return 0
    try:
        if not _reporter:
            raise LookupError("no reporter")
        _reporter[0](counts)
    except Exception:  # noqa: BLE001 - a failed report must not fail a request; try again later
        with _lock:
            _refused.update(counts)
        return 0
    return sum(counts.values())


class MissingContextError(RuntimeError):
    """Code tried to touch tenant data with no cell/tenant bound. Always a bug: fail closed."""


@dataclass(frozen=True)
class CellContext:
    cell_id: str
    tenant_id: uuid.UUID

    def __post_init__(self) -> None:
        if not _CELL_ID.match(self.cell_id):
            raise ValueError("invalid cell id")
        if not isinstance(self.tenant_id, uuid.UUID):
            raise ValueError("tenant_id must be a UUID")


_current: ContextVar[CellContext | None] = ContextVar("cell_context", default=None)


def get_context() -> CellContext | None:
    return _current.get()


def require_context() -> CellContext:
    ctx = _current.get()
    if ctx is None:
        raise MissingContextError("no cell/tenant context is bound")
    return ctx


def build_context(tenant_id: uuid.UUID, claimed_cell_id: str | None = None) -> CellContext:
    """The cell is whatever THIS deployment is. A token claiming another cell is refused."""
    cell_id: str = settings.ZOIKO_CELL_ID
    if claimed_cell_id is not None and claimed_cell_id != cell_id:
        _note_refused("token", claimed_cell_id)
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return CellContext(cell_id=cell_id, tenant_id=tenant_id)


@contextmanager
def bind_context(ctx: CellContext) -> Iterator[CellContext]:
    """Set the context for Python code only (no database call). Used by request middleware."""
    token = _current.set(ctx)
    try:
        yield ctx
    finally:
        _current.reset(token)


_APPLY = "SELECT set_config('app.cell_id', %s, true), set_config('app.tenant_id', %s, true)"


def _apply_to_database(cell_id: str, tenant_id: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute(_APPLY, [cell_id, tenant_id])


@contextmanager
def tenant_transaction(ctx: CellContext | None = None) -> Iterator[CellContext]:
    """Run a block inside ONE transaction that is scoped to the given (or bound) tenant."""
    ctx = ctx or require_context()
    if ctx.cell_id != settings.ZOIKO_CELL_ID:
        _note_refused("transaction", ctx.cell_id)
        raise ZoikoError(ErrorCode.POLICY_DENIED)  # never act for a cell we are not
    previous = _current.get()
    token = _current.set(ctx)
    try:
        with transaction.atomic():
            _apply_to_database(ctx.cell_id, str(ctx.tenant_id))
            yield ctx
            # Normal exit only: put the outer block's tenant back (or clear). If the block
            # raised, the rollback undoes the settings by itself, and running SQL in an aborted
            # transaction would hide the real error.
            if previous is not None:
                _apply_to_database(previous.cell_id, str(previous.tenant_id))
            else:
                _apply_to_database("", "")
    finally:
        _current.reset(token)
