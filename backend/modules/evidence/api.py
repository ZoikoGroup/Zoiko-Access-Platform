"""Public interface of the evidence module (D17).

This is the ONLY module other domain modules may import from `modules.evidence`.
Everything else (models, services, domain rules) is private. Enforced by import-linter.
"""
from .audit import (
    ChainReport,
    Entry,
    activity_summary,
    chain_length,
    recent_events,
    record,
    record_many,
    verify_chain,
    verify_since_checkpoint,
)
from .disclosures import list_disclosures, record_disclosure
from .models import AuditOutcome

__all__ = [
    "AuditOutcome", "ChainReport", "Entry", "activity_summary", "chain_length", "list_disclosures",
    "recent_events",
    "record", "record_disclosure", "record_many", "verify_chain", "verify_since_checkpoint",
]
