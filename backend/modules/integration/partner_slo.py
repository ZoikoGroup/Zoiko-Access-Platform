"""A partner that misses its delivery target gets its own incident (GHE-20 G-09, DEV-463).

GHE-20 G-09: "Partner contract SLO breached but platform SLO green -> partner incident raised,
separately reported." The platform's own budget (foundation/error_budget.py) counts requests to
Zoiko. It stays green when one partner's system stops taking what we send. So each webhook address
is measured on its own: of the deliveries queued in the last 24 hours that have been tried,
the share delivered. Below the target (PARTNER_DELIVERY_TARGET, default 99%) with at least
MIN_DELIVERIES tried, an incident opens on Zoiko's console with `partner_ref` set to that
address. Its details give the partner's figure and the platform's own budget state side by side,
so the two are reported apart. One open incident per address: the next check adds nothing while
it stands. No patient data: counts and the address's label only.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.conf import settings

from foundation import error_budget
from foundation.cell_context import tenant_transaction
from foundation.timeutil import Clock, utc_now
from modules.trust import api as trust

from .models import DeliveryState, WebhookDelivery, WebhookEndpoint

CHECK_EVERY_SECONDS = 60 * 60
WINDOW = dt.timedelta(hours=24)
MIN_DELIVERIES = 20
DEFAULT_TARGET = 0.99
# What counts against a partner: given up, or still being retried after a try (a partner's delay
# counts). Part of the agreed SLI definition (readiness/sli_definition.py, E-07).
FAILING_STATES = (DeliveryState.DEAD_LETTER, DeliveryState.RETRYING)


def target() -> float:
    raw = float(getattr(settings, "PARTNER_DELIVERY_TARGET", DEFAULT_TARGET))
    return min(max(raw, 0.5), 1.0)


def measure(clock: Clock | None = None) -> list[dict[str, Any]]:
    """Each webhook address of the bound customer over the last 24 hours."""
    since = utc_now(clock) - WINDOW
    goal = target()
    out: list[dict[str, Any]] = []
    for endpoint in WebhookEndpoint.objects.all().order_by("created_at"):
        rows = WebhookDelivery.objects.filter(endpoint=endpoint, created_at__gte=since)
        delivered = rows.filter(state=DeliveryState.DELIVERED).count()
        failing = rows.filter(state__in=FAILING_STATES, attempts__gte=1).count()
        tried = delivered + failing
        rate = delivered / tried if tried else 1.0
        out.append({
            "endpoint_ref": endpoint.public_id, "label": endpoint.label, "tried": tried,
            "delivered": delivered, "rate": round(rate, 4), "target": goal,
            "breached": tried >= MIN_DELIVERIES and rate < goal,
        })
    return out


def _platform_state() -> str:
    budget = error_budget.summary()["budgets"]["availability"]
    return str(budget["state"])


def check_all_tenants(clock: Clock | None = None) -> int:
    """For the worker: open one partner incident per address below target. Returns how many."""
    breaches: list[tuple[str, dict[str, Any]]] = []
    for tenant in trust.list_tenants():
        if tenant.get("type") == "platform":
            continue
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            breaches += [(tenant["public_id"], m) for m in measure(clock) if m["breached"]]
    if not breaches:
        return 0
    platform = _platform_state()
    opened = 0
    for tenant_ref, m in breaches:
        row = trust.open_platform_incident(
            title=f"Partner delivery target missed ({m['endpoint_ref']})",
            details=(
                f"Partner address {m['label']!r} of customer {tenant_ref}: {m['delivered']} of "
                f"{m['tried']} deliveries in the last 24 hours ({m['rate']:.1%}), below the "
                f"partner target of {m['target']:.1%}. Platform availability budget: {platform}. "
                "This is a partner incident, reported apart from the platform's own service level."
            ),
            safety_impact=False,
            clock=clock,
            partner_ref=m["endpoint_ref"],
        )
        opened += row is not None
    return opened
