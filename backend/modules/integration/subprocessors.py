"""GHE-16 TC56 (DEV-459): a partner changes a subprocessor (a vendor that handles our data for
it) without approval.

Each partner key carries the list of subprocessors the clinic approved. The partner states its
current list through the public API. If it differs, the new list waits for the clinic's
administrator and the key is HELD meanwhile: its events are refused and the public API answers
only `ping` and this list. Approving makes the new list the approved one; the partner putting
back the approved list also lifts the hold. Names, countries and purposes only: never a person.
"""
from __future__ import annotations

import re
from typing import Any

from django.db import transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy

from .models import ClientState, PartnerClient

MAX_ITEMS = 20
_COUNTRY = re.compile(r"^[A-Z]{2}$")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _text(value: Any, field: str, low: int, high: int) -> str:
    words = " ".join(str(value or "").split()) if isinstance(value, str) else ""
    if not low <= len(words) <= high or any(ord(ch) < 32 or ch in "<>{}" for ch in words):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])
    return words


def clean_list(value: Any) -> list[dict[str, str]]:
    """At most 20 entries of {name, country, purpose}; returned sorted, duplicates refused."""
    if not isinstance(value, list) or len(value) > MAX_ITEMS:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subprocessors"])
    out = []
    for item in value:
        if not isinstance(item, dict) or set(item) != {"name", "country", "purpose"}:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subprocessors"])
        country = str(item["country"]).strip().upper()
        if not _COUNTRY.match(country):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["country"])
        out.append({"name": _text(item["name"], "name", 2, 80), "country": country,
                    "purpose": _text(item["purpose"], "purpose", 3, 120)})
    out.sort(key=lambda d: (d["name"].lower(), d["country"], d["purpose"].lower()))
    if len({(d["name"].lower(), d["country"]) for d in out}) != len(out):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subprocessors"])
    return out


def is_held(row: PartnerClient) -> bool:
    return row.proposed_subprocessors is not None


def refuse_if_held(row: PartnerClient) -> None:
    if is_held(row):
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["subprocessor_change"])


def status(row: PartnerClient) -> dict[str, Any]:
    return {"approved": list(row.subprocessors or []),
            "proposed": row.proposed_subprocessors,
            "held": is_held(row),
            "proposed_at": (row.subprocessors_proposed_at.isoformat()
                            if row.subprocessors_proposed_at else None)}


def status_of(client_ref: str) -> dict[str, Any]:
    row = PartnerClient.objects.filter(public_id=client_ref, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return status(row)


def declare(client_ref: str, value: Any, clock: Clock | None = None) -> dict[str, Any]:
    """The partner states its current subprocessors (customer bound)."""
    items = clean_list(value)
    with transaction.atomic():
        row = PartnerClient.objects.select_for_update().filter(
            public_id=client_ref, state=ClientState.ACTIVE, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if items == list(row.subprocessors or []):
            changed = is_held(row)
            row.proposed_subprocessors, row.subprocessors_proposed_at = None, None
        else:
            changed = items != row.proposed_subprocessors
            row.proposed_subprocessors = items
            if changed:
                row.subprocessors_proposed_at = utc_now(clock)
        if changed:
            row.entity_version += 1
            row.save(update_fields=["proposed_subprocessors", "subprocessors_proposed_at",
                                    "entity_version", "updated_at"])
            record(actor_ref=row.public_id, action="integration.subprocessors_declared",
                   object_type="partner_client", object_ref=row.public_id,
                   outcome=AuditOutcome.ALLOWED, details={"held": is_held(row)})
        return status(row)


def approve(
    *, client_ref: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """The clinic's administrator approves the waiting list: it becomes the approved one and the
    hold is lifted. The caller has checked the person may manage partners."""
    policy.check_receipt(decision, actor_public_id=actor_public_id,
                         operation="write:integration", organization_public_id=organization_ref)
    with transaction.atomic():
        row = PartnerClient.objects.select_for_update().filter(
            public_id=client_ref, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if not is_held(row):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.subprocessors = row.proposed_subprocessors
        row.proposed_subprocessors, row.subprocessors_proposed_at = None, None
        row.entity_version += 1
        row.save(update_fields=["subprocessors", "proposed_subprocessors",
                                "subprocessors_proposed_at", "entity_version", "updated_at"])
        record(actor_ref=actor_public_id, action="integration.subprocessors_approved",
               object_type="partner_client", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
        from .inbound import client_dict  # inbound imports this module

        return client_dict(row)
