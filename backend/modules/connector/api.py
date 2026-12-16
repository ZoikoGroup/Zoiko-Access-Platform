"""Public interface of the connector module (D14, GHE-13/22).

This is the ONLY module other domain modules may import from `modules.connector`.
Everything else (models, services, domain rules) is private. Enforced by import-linter.
"""
from . import certification, plugins
from .adapters import (
    Adapter,
    AdapterTimeout,
    AdapterUnavailable,
    AdapterUnsupported,
    OperationView,
    Outcome,
    PartnerResult,
    can_cancel,
    is_simulated,
    register,
    registered,
)
from .certification import is_live
from .circuit import circuits, is_down
from .circuit import reset as reset_circuit
from .services import (
    backlog,
    cancel_unsent,
    get_operation,
    hold_switched_off,
    is_source_confirmed,
    list_operations,
    operation_history,
    reconcile_due,
    recover_stuck,
    redrive,
    register_stop_rule,
    request_operation,
    request_retraction,
    resolve_by_hand,
    send_due,
    withdraw,
)

__all__ = [
    "Adapter", "AdapterTimeout", "AdapterUnavailable", "AdapterUnsupported", "OperationView",
    "Outcome", "certification", "circuits", "is_down", "is_live", "is_simulated", "plugins",
    "reset_circuit", "backlog",
    "PartnerResult", "get_operation", "is_source_confirmed", "list_operations",
    "operation_history", "reconcile_due", "recover_stuck", "hold_switched_off", "redrive",
    "register", "register_stop_rule", "registered", "can_cancel", "request_operation",
    "request_retraction", "resolve_by_hand", "send_due", "cancel_unsent", "withdraw",
]
