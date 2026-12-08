"""Accepting a known flaw is a signed, time-limited decision, never silent (GHE-15 B-04, DEV-472).

GHE-15 B-04: "Unresolved critical launch vulnerability -> Release veto, exception signoff not
silently assumed." CI's dependency audit (pip-audit) fails on any known flaw, so nothing ships with
one. The only way past a flaw that cannot be fixed yet is an entry in
`security/vulnerability_exceptions.json`, and an entry counts only when it is complete:

  * id and package named; a reason of at least 20 characters;
  * signed by two DIFFERENT people;
  * decided_on and expires_on dates, expiring at most MAX_DAYS after the decision.

`problems()` lists what is wrong with the file. An expired or incomplete entry is a problem, and
CI fails on any problem (`python -m foundation.vuln_exceptions --check`). `ignore_args()` gives
pip-audit's `--ignore-vuln` arguments for the valid, unexpired entries only.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

FILE = Path(__file__).resolve().parent.parent / "security" / "vulnerability_exceptions.json"
MAX_DAYS = 90


def _date(value: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError:
        return None


def entry_problems(entry: dict[str, Any], today: dt.date) -> list[str]:
    name = str(entry.get("id") or "?")
    found = []
    if not str(entry.get("id") or "").strip() or not str(entry.get("package") or "").strip():
        found.append(f"{name}: id and package are required")
    if len(str(entry.get("reason") or "").strip()) < 20:
        found.append(f"{name}: a reason of at least 20 characters is required")
    signers = [str(s).strip().lower() for s in entry.get("signed_by") or [] if str(s).strip()]
    if len(set(signers)) < 2:
        found.append(f"{name}: two different people must sign it")
    decided, expires = _date(entry.get("decided_on")), _date(entry.get("expires_on"))
    if decided is None or expires is None:
        found.append(f"{name}: decided_on and expires_on dates are required")
    elif expires < decided or (expires - decided).days > MAX_DAYS:
        found.append(f"{name}: it may last at most {MAX_DAYS} days")
    elif expires < today:
        found.append(f"{name}: expired on {expires.isoformat()}; fix the flaw or decide again")
    return found


def load(path: Path = FILE) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [dict(e) for e in data.get("exceptions", [])]


def problems(entries: list[dict[str, Any]], today: dt.date | None = None) -> list[str]:
    day = today or dt.date.today()
    return [p for e in entries for p in entry_problems(e, day)]


def ignore_args(entries: list[dict[str, Any]], today: dt.date | None = None) -> list[str]:
    day = today or dt.date.today()
    args: list[str] = []
    for e in entries:
        if not entry_problems(e, day):
            args += ["--ignore-vuln", str(e["id"]).strip()]
    return args


def main(argv: list[str]) -> int:
    entries = load()
    if "--check" in argv:
        found = problems(entries)
        for line in found:
            print(line)
        print(f"{len(entries)} accepted flaw(s), {len(found)} problem(s)")
        return 1 if found else 0
    print(" ".join(ignore_args(entries)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
