"""Public interface of the ai module (D18). OFF BY DEFAULT: nothing runs without an authorized
permit.

This is the ONLY module other domain modules may import from `modules.ai`.
"""

from . import assist
from .assist import ASSIST
from .permits import (
    FORBIDDEN_TOOLS,
    advance,
    check_permit,
    create_permit,
    list_permits,
    permit_dict,
    sign_off,
    zoiko_sign,
)
from .providers import REPLY_DRAFT, register_builtin
from .redact import redact
from .runs import decide, digest, feature_digests, register_provider, run

__all__ = [
    "ASSIST",
    "FORBIDDEN_TOOLS",
    "REPLY_DRAFT",
    "advance",
    "assist",
    "check_permit",
    "create_permit",
    "decide",
    "digest",
    "feature_digests",
    "list_permits",
    "permit_dict",
    "redact",
    "register_builtin",
    "register_provider",
    "run",
    "sign_off",
    "zoiko_sign",
]
