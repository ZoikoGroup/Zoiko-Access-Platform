"""Where do the database's logs actually reach? (GHE-18 D-03, DEV-799).

`recovery_plan.restore_gap` compares the time a restore was asked for with the time the logs reach,
but until now a person typed the second time in. This reads it from the database itself:

  * on a standby (`pg_is_in_recovery`): the time of the last change it has replayed;
  * on a primary: the time the last write-ahead log file was archived (`pg_stat_archiver`), which
    is how far a point-in-time restore can go;
  * anything else (no archiving, no permission, a connection problem): "unknown". It never guesses
    and never raises, so the page can say "enter it by hand".

It reports a time and where it came from. Nothing about people or data.
"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from django.db import connection

log = logging.getLogger("zoiko.log_reach")

SOURCES = ("replica_replay", "wal_archive", "unknown")


def read() -> dict[str, Any]:
    """`{"reach": ISO time or None, "source": one of SOURCES}`."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_is_in_recovery()")
            row = cursor.fetchone()
            if row and row[0]:
                cursor.execute("SELECT pg_last_xact_replay_timestamp()")
                return _answer(cursor.fetchone(), "replica_replay")
            cursor.execute("SELECT last_archived_time FROM pg_stat_archiver")
            return _answer(cursor.fetchone(), "wal_archive")
    except Exception as exc:  # noqa: BLE001 - "unknown" is an answer; the error text is not shown
        log.warning("log_reach_unreadable type=%s", type(exc).__name__)
        return {"reach": None, "source": "unknown"}


def _answer(row: Any, source: str) -> dict[str, Any]:
    value = row[0] if row else None
    if not isinstance(value, dt.datetime):
        return {"reach": None, "source": "unknown"}
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return {"reach": value.astimezone(dt.timezone.utc).isoformat(), "source": source}
