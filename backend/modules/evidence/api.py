"""Public interface of the evidence module (D17).

This is the ONLY module other domain modules may import from `modules.evidence`.
Everything else (models, services, domain rules) is private. Enforced by import-linter.
"""
from .audit import (
    ChainReport,
    Entry,
    action_families,
    activity_summary,
    audit_trusted,
    chain_length,
    count_recent,
    event_detail,
    recent_events,
    record,
    record_many,
    search_events,
    verify_chain,
    verify_since_checkpoint,
)
from .completeness import privileged_gaps
from .disclosures import list_disclosures, record_disclosure
from .models import AuditOutcome

__all__ = [
    "AuditOutcome", "ChainReport", "Entry", "activity_summary", "chain_length", "count_recent",
    "list_disclosures",
    "action_families", "event_detail", "recent_events", "search_events",
    "privileged_gaps", "record", "record_disclosure", "record_many", "verify_chain",
    "verify_since_checkpoint", "audit_trusted",
]
