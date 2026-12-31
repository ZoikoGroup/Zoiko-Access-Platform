"""When the global control plane cannot be reached, the cell grants nothing new (GHE-04 AT-18,
DEV-757). What was granted stays in force and everything that only takes access away keeps
working; what would ADD an entitlement is refused until the operator says contact is back.

"Lost" is declared by the operator (`ZOIKO_CONTROL_PLANE_LOST`, set by deployment tooling), not
detected: there is no separate control plane process in this build to detect it from."""
from __future__ import annotations

from django.conf import settings

from foundation.errors import ErrorCode, ZoikoError

# Each way a new entitlement is added, named for the page that lists them.
GATED = (
    ("role_grant", "A person is given a role at a site"),
    ("transfer_approval", "A country approves a data transfer corridor"),
    ("support_access_approval", "A customer approves Zoiko support access"),
)
KINDS = tuple(k for k, _ in GATED)


def lost() -> bool:
    return str(getattr(settings, "ZOIKO_CONTROL_PLANE_LOST", "")).strip().lower() in (
        "1", "true", "yes", "on")


def refuse_if_lost(kind: str) -> None:
    """Call before adding an entitlement. Nothing is written when it refuses."""
    if kind not in KINDS:
        raise ValueError(kind)
    if lost():
        raise ZoikoError(ErrorCode.SERVICE_UNAVAILABLE, fields=["control_plane"])


def status() -> dict[str, object]:
    held = lost()
    return {
        "lost": held,
        "mode": "no new entitlements" if held else "normal",
        "refused": [{"kind": k, "label": label} for k, label in GATED] if held else [],
        "still_works": [
            "Everything already granted stays in force",
            "Ending a role, suspending a login and ending a support grant",
            "Care, booking and messaging for people who already have access",
        ],
    }
