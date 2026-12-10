"""When the cell's database can only be read, say so and refuse writes cleanly (GHE-15 C-07,
DEV-467).

GHE-15 C-07: "Region becomes read-only -> Uncertain writes denied, old state explicitly
read-only." A database becomes read-only when it fails over to a standby that is not yet promoted,
or when operators set it so during an incident. Then:

  * every write request (POST, PUT, PATCH, DELETE) is refused BEFORE any work is done: 503
    SERVICE_UNAVAILABLE with field `read_only` and Retry-After, so nothing is half done and the
    caller knows to try again rather than assume it happened;
  * reads still answer, marked `X-Zoiko-Read-Only: 1` so the apps can show that what is on screen
    cannot change now. A read that must record an audit entry cannot do so, and is refused the
    same way: nothing is shown without its record;
  * a write that reaches the database anyway (Postgres "read-only transaction", SQLSTATE 25006)
    becomes the same 503, never a 500.

Read-only is ZOIKO_READ_ONLY (operators: set it to stop writes on purpose) or what the database
itself reports (`transaction_read_only`), checked at most every CHECK_SECONDS.
"""
from __future__ import annotations

import logging
import time

from django.conf import settings
from django.db import connection

log = logging.getLogger("zoiko.read_only")

CHECK_SECONDS = 15.0
HEADER = "X-Zoiko-Read-Only"
WRITES = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_READ_ONLY_STATE = "25006"
_cache: dict[str, float | bool] = {"until": 0.0, "value": False}


def forget() -> None:
    _cache["until"], _cache["value"] = 0.0, False


def _database_says() -> bool:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SHOW transaction_read_only")
            row = cursor.fetchone()
        return bool(row) and str(row[0]).lower() == "on"
    except Exception as exc:  # noqa: BLE001 - an unreachable database is another alarm's job
        log.warning("read_only_check_failed type=%s", type(exc).__name__)
        return False


def is_read_only(now: float | None = None) -> bool:
    if bool(getattr(settings, "ZOIKO_READ_ONLY", False)):
        return True
    at = time.monotonic() if now is None else now
    if at >= float(_cache["until"]):
        _cache["value"] = _database_says()
        _cache["until"] = at + CHECK_SECONDS
    return bool(_cache["value"])


def is_read_only_error(exc: BaseException | None) -> bool:
    """True when this exception (or what caused it) is the database refusing a write because it
    is read-only."""
    seen = 0
    while exc is not None and seen < 5:
        if getattr(exc, "sqlstate", None) == _READ_ONLY_STATE or \
                getattr(exc, "pgcode", None) == _READ_ONLY_STATE or \
                type(exc).__name__ == "ReadOnlySqlTransaction":
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False
