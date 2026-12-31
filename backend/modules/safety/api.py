"""Public interface of the safety module (D08): the hazard register.

This is the ONLY module other domain modules may import from `modules.safety`.
"""

from . import conditions
from .care_operators import add as add_care_operator
from .care_operators import list_all as list_care_operators
from .care_operators import retire as retire_care_operator
from .controls import (
    control_in_force,
    controls_of,
    test_status,
    trace,
    verified_controls,
    verified_test_refs,
)
from .controls import propose as propose_control
from .controls import verify as verify_control
from .controls import withdraw as withdraw_control
from .escalation import approve as approve_escalation
from .escalation import current_wait_hours as escalation_wait_hours
from .escalation import list_protocols as list_escalation_protocols
from .escalation import propose as propose_escalation
from .escalation import reject as reject_escalation
from .manufacturers import add as add_manufacturer
from .manufacturers import list_all as list_manufacturers
from .manufacturers import retire as retire_manufacturer
from .purposes import (
    age_limits_of,
    claim_history,
    excluded_conditions_of,
    list_purposes,
    missing_for,
    missing_recovery_for,
    propose,
    retired_for,
    specialties_of,
    users_of,
)
from .purposes import (
    approve as approve_purpose,
)
from .purposes import (
    retire as retire_purpose,
)
from .services import (
    accept,
    assess,
    ensure_seed,
    hazard_dict,
    history,
    list_hazards,
    resolution_summary,
    retire,
    review,
)

__all__ = [
    "conditions",
    "approve_escalation", "escalation_wait_hours", "list_escalation_protocols",
    "propose_escalation", "reject_escalation",
    "control_in_force", "verified_controls",
    "controls_of", "propose_control", "test_status", "trace", "verify_control", "withdraw_control",
    "verified_test_refs",
    "approve_purpose", "add_manufacturer", "list_manufacturers", "retire_manufacturer",
    "add_care_operator", "list_care_operators", "retire_care_operator",
    "claim_history",
    "list_purposes",
    "missing_for", "age_limits_of", "excluded_conditions_of", "specialties_of", "users_of",
    "retired_for",
    "missing_recovery_for",
    "propose",
    "retire_purpose",
    "accept",
    "assess",
    "ensure_seed",
    "hazard_dict",
    "history",
    "list_hazards",
    "resolution_summary",
    "retire",
    "review",
]
