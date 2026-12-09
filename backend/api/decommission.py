"""GET platform/decommission-check[?customer=<id>]: may this customer, or the whole cell, be torn
down? HOLD with the counts that hold it, or CLEAR (GHE-15 A-10, D-10; DEV-465). Rules:
modules/readiness/decommission.py. Zoiko support and safety staff; every check is audited."""
from __future__ import annotations

from django.http import HttpRequest, HttpResponse, JsonResponse

from modules.readiness import api as readiness
from modules.trust import api as trust

from .support import endpoint
from .views import _authorize, _platform_only


@endpoint("GET")
def platform_decommission_check(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    found = readiness.decommission.check(customer_ref=request.GET.get("customer", "").strip(),
                                         actor_ref=auth.actor_public_id)
    return JsonResponse(found)
