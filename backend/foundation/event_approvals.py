"""Who approved each event (GHE-13 T-02, DEV-758, the lead's answer to DEV-600).

The catalogue (event_catalog.py) says what each event carries. This module says who agreed to it.
A new event, or a change to what one carries (its schema hash), needs a recorded approval:
  - the integration lead, for every event;
  - the clinical safety officer as well, for every event about a person. Only the subjects in
    NOT_ABOUT_A_PERSON are exempt: an unknown subject is treated as about a person.

The record is foundation/event_approvals.json, reviewed like code:
  baseline   the catalogue as it stood when this rule began (21 December 2026), by schema hash.
             No sign-off is claimed for these; they keep working until they change.
  approvals  one entry per approved event and schema hash: who, in which role, on which day.
A test fails on any event without the approvals it needs (problems()). To record one, run
`python scripts/approve_event.py <event> --lead "<name>" [--safety "<name>"]`.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from . import event_catalog

PATH = Path(__file__).with_name("event_approvals.json")
AGREED_IN = "DEV-758"
# What these subjects are about is never a person: a clinic's service, a staff role, a test ping.
NOT_ABOUT_A_PERSON = frozenset({"service", "role_assignment", "webhook"})


def load() -> dict[str, Any]:
    return json.loads(PATH.read_text(encoding="utf-8"))


def about_a_person(event_type: str) -> bool:
    return event_catalog._all()[event_type][0] not in NOT_ABOUT_A_PERSON


def needed(event_type: str) -> tuple[str, ...]:
    """The roles that must approve this event."""
    if about_a_person(event_type):
        return ("integration_lead", "safety_officer")
    return ("integration_lead",)


def status(event_type: str, record: dict[str, Any] | None = None) -> str:
    """baseline | approved | missing:<role,...> | unapproved."""
    record = record or load()
    current = event_catalog.schema_hash(event_type)
    if record.get("baseline", {}).get(event_type) == current:
        return "baseline"
    entries = [a for a in record.get("approvals", [])
               if a.get("event") == event_type and a.get("schema_hash") == current]
    if not entries:
        return "unapproved"
    gaps = [role for role in needed(event_type)
            if not any(str(a.get(role, "")).strip() for a in entries)]
    return f"missing:{','.join(gaps)}" if gaps else "approved"


def problems(record: dict[str, Any] | None = None) -> list[str]:
    """Every event without the approvals it needs, and approvals of events that do not exist."""
    record = record or load()
    out = []
    if record.get("agreed_in") != AGREED_IN:
        out.append(f"event_approvals.json: agreed_in must be {AGREED_IN}")
    events = event_catalog._all()
    for event_type in sorted(events):
        state = status(event_type, record)
        if state == "unapproved":
            out.append(f"{event_type}: new or changed, and nobody has approved it "
                       f"(needs {' and '.join(needed(event_type))})")
        elif state.startswith("missing:"):
            out.append(f"{event_type}: approval still needs {state.split(':', 1)[1]}")
    for entry in record.get("approvals", []):
        if entry.get("event") not in events:
            out.append(f"{entry.get('event')}: approved but not in the catalogue")
        try:
            dt.date.fromisoformat(str(entry.get("approved_on")))
        except ValueError:
            out.append(f"{entry.get('event')}: approved_on must be a date (YYYY-MM-DD)")
    return out


def approve(record: dict[str, Any], event_type: str, *, lead: str, safety: str = "",
            on: dt.date) -> dict[str, Any]:
    """Add an approval of the event as it now stands. Refuses one that would still fall short."""
    if event_type not in event_catalog._all():
        raise ValueError(f"{event_type} is not in the catalogue")
    if not lead.strip():
        raise ValueError("the integration lead's name is needed")
    if about_a_person(event_type) and not safety.strip():
        raise ValueError(f"{event_type} is about a person: the clinical safety officer's name "
                         "is needed too")
    entry = {"event": event_type, "schema_hash": event_catalog.schema_hash(event_type),
             "integration_lead": lead.strip(), "approved_on": on.isoformat()}
    if safety.strip():
        entry["safety_officer"] = safety.strip()
    record.setdefault("approvals", []).append(entry)
    return entry
