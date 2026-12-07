"""Public interface of the policy module (D02).

This is the ONLY module other domain modules may import from `modules.policy`.
Everything else (models, services, domain rules) is private. Enforced by import-linter.
"""
from .engine import (
    Decision,
    NoRelationships,
    Reason,
    RelationshipChecker,
    TrustRelationships,
    allowed_among,
    authorize,
    check_receipt,
    decide,
    decide_each,
    decision_counts,
    decisions_about,
    denial_summary,
    recent_decisions,
)
from .rules import POLICY_DIGEST, role_capabilities

__all__ = [
    "POLICY_DIGEST", "role_capabilities", "Decision", "NoRelationships", "Reason",
    "RelationshipChecker",
    "TrustRelationships",
    "allowed_among", "authorize", "check_receipt", "decide", "decide_each",
    "decision_counts", "decisions_about",
    "denial_summary", "recent_decisions",
]
