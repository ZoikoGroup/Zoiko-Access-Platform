"""The staff console's Exceptions screen: partner operations that need a person.

Every endpoint asks the policy engine first, in the signed-in person's own organization, and every
list is limited to that organization: one clinic never sees another clinic's operations. Nothing
here sends a patient's name or details: only references, states and codes. Workflow escalations
are on the Workflows screen (modules/orchestration, DEV-211); held results on their own card.
"""
from __future__ import annotations

from django.http import HttpRequest, HttpResponse, JsonResponse

from foundation.cell_context import tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from modules.connector import api as connector
from modules.trust import api as trust

from .support import endpoint, is_allowed
from .views import _authorize, _staff_only

ATTENTION_STATES = ("unknown", "dead")
WAITING_STATES = ("pending", "sent", "accepted")
RECENT_LIMIT = 20


def _org(auth: trust.Authenticated) -> str:
    """The organization this person acts in. Staff-console accounts only."""
    org = _staff_only(auth)
    if not org:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


@endpoint("GET")
def staff_exceptions(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """What needs a person: partner operations whose outcome is unknown or that gave up. Plus
    what is in flight and what just finished."""
    org = _org(auth)
    _authorize(auth, "read:workflow", organization_public_id=org)
    can_act = is_allowed(auth, "write:workflow", organization_public_id=org)
    with tenant_transaction():
        operations = connector.list_operations(organization_ref=org, limit=200)
    return JsonResponse({
        "can_act": can_act,
        "connector": {
            "attention": [o for o in operations if o["state"] in ATTENTION_STATES],
            "waiting": [o for o in operations if o["state"] in WAITING_STATES],
            "recent": [o for o in operations
                       if o["state"] in ("confirmed", "rejected")][:RECENT_LIMIT],
        },
    })
