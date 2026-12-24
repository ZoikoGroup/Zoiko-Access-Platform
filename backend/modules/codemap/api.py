"""Public interface of the codemap module (DEV-322): local codes mapped to SNOMED CT by two people,
and the units each test's values are filed in, with approved conversions (DEV-868). Every function
runs with the platform tenant bound.

This is the ONLY module other domain modules may import from `modules.codemap`.
"""

from .models import RejectReason
from .services import (
    approve,
    approve_unit,
    list_mappings,
    list_units,
    lookup,
    note_seen,
    note_unit,
    propose,
    propose_unit,
    reject,
    reject_unit,
    unit_rules,
    waiting_count,
)

__all__ = [
    "RejectReason",
    "approve",
    "approve_unit",
    "list_mappings",
    "list_units",
    "lookup",
    "note_seen",
    "note_unit",
    "propose",
    "propose_unit",
    "reject",
    "reject_unit",
    "unit_rules",
    "waiting_count",
]
