"""Who holds a current offline copy of the runbooks (GHE-18 G-05, DEV-760).

If the cloud console is down the runbooks in the repository may be out of reach, so each on-call
holder keeps an offline copy (scripts/export_runbooks.py). The copy carries a short fingerprint of
the runbook text it was made from. `deploy/runbook_copies.json` records, for each holder, the
fingerprint they hold and the day they confirmed it. A copy is STALE when its fingerprint is not the
current one, and a confirmation is OLD after 90 days. Holders are named by role or initials, never
by phone number or e-mail; the contacts themselves stay outside the repository."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path

MIN_HOLDERS = 2
OLD_AFTER_DAYS = 90
WARN_AFTER_DAYS = 75
LISTED = re.compile(r"\]\((\d\d-[a-z0-9-]+\.md)\)")


def runbook_fingerprint(runbooks: Path) -> str:
    """12 hex characters over the README and every runbook it lists, in README order."""
    readme = (runbooks / "README.md").read_text(encoding="utf-8")
    h = hashlib.sha256(readme.strip().encode())
    for name in dict.fromkeys(LISTED.findall(readme)):
        h.update(b"\0" + name.encode() + b"\0")
        h.update((runbooks / name).read_text(encoding="utf-8").strip().encode())
    return h.hexdigest()[:12]


def problems(path: Path, current: str, today: dt.date, *, require: bool = False
             ) -> tuple[list[str], list[str]]:
    """(problems, warnings) for the register of offline copies."""
    if not path.is_file():
        return (["there is no register of offline runbook copies"] if require else []), []
    holders = json.loads(path.read_text(encoding="utf-8")).get("holders", [])
    found: list[str] = []
    warn: list[str] = []
    good = 0
    for h in holders:
        who = str(h.get("holder", "")).strip()
        if not who:
            found.append("a holder has no name")
            continue
        try:
            day = dt.date.fromisoformat(str(h.get("confirmed_on", "")))
        except ValueError:
            found.append(f"{who}: no valid confirmation date")
            continue
        age = (today - day).days
        if str(h.get("fingerprint", "")) != current:
            found.append(f"{who}: holds an out-of-date copy (made after a runbook changed? "
                         "make a new one)")
        elif age > OLD_AFTER_DAYS:
            found.append(f"{who}: last confirmed {age} days ago")
        else:
            good += 1
            if age > WARN_AFTER_DAYS:
                warn.append(f"{who}: confirmation is {age} days old")
    if require and good < MIN_HOLDERS:
        found.append(f"only {good} on-call holder(s) hold a current copy; "
                     f"at least {MIN_HOLDERS} are needed")
    return found, warn
