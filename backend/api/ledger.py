"""The staff "Ledger" screen (DEV-572): the double-entry ledger behind a clinic's bills.

Read: who owes what, the trial balance, the journal, and the checks that compare the ledger with
the bills. Staff who may read billing see it; bringing earlier bills into the ledger is the clinic
administrator's (R13) act, and is recorded.
"""
from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo

from django.http import HttpRequest, HttpResponse, JsonResponse

from foundation.cell_context import tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import get_zone, utc_now
from modules.billing import api as billing
from modules.catalog import api as catalog
from modules.claim import api as claim
from modules.trust import api as trust

from .support import endpoint, json_body, text
from .views import _add_names, _authorize, _my_customer, _platform_context, _staff_only


def _org(auth: trust.Authenticated) -> str:
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


def _claims(auth: trust.Authenticated, org: str) -> list[dict[str, Any]]:
    """This site's approved and paid claims (they live where clinics and insurers meet). A
    deployment with no such shared space has no claims: the ledger works without it."""
    try:
        platform = _platform_context()
    except ZoikoError as problem:
        if problem.code != ErrorCode.SERVICE_UNAVAILABLE:
            raise
        return []
    with tenant_transaction(platform):
        return claim.money_facts(tenant_ref=_my_customer(auth), organization_ref=org)


@endpoint("GET")
def staff_ledger(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The checks, the trial balance, what each patient owes or has paid that matched no bill,
    and what insurers still owe on approved claims."""
    org = _org(auth)
    _authorize(auth, "read:billing", organization_public_id=org)
    claims = _claims(auth, org)
    with tenant_transaction():
        checks = billing.ledger.reconcile(org, claims)
        trial = billing.ledger.trial_balance(org)
        owed = billing.ledger.balances(org)
        outstanding = billing.ledger.insurers_owe(org)
    insurers = [
        {"claim_no": c["claim_no"], "payer": c["payer"], "person_ref": c["person_ref"],
         "currency": c["currency"], "owed_minor": outstanding[c["public_id"]],
         "approved_at": c["decided_at"].isoformat()}
        for c in claims if c["public_id"] in outstanding
    ]
    _add_names(auth, owed + insurers, "person_ref")
    return JsonResponse({"checks": checks, "trial_balance": trial, "balances": owed,
                         "insurers": insurers,
                         "can_post_history": "R13" in auth.roles})


def _clock(org: str) -> ZoneInfo:
    """The clinic's own clock (UTC when its places do not share one). Needs a transaction."""
    return get_zone(catalog.organization_zone(org)["zone"])


@endpoint("GET")
def staff_money(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Where the money stands today: totals per currency, what has waited how long, and the
    longest-waiting bills and claims."""
    org = _org(auth)
    _authorize(auth, "read:billing", organization_public_id=org)
    claims = _claims(auth, org)
    with tenant_transaction():
        out = billing.money.overview(org, claims, _clock(org), utc_now())
    _add_names(auth, out["late_bills"] + out["waiting_claims"], "person_ref")
    return JsonResponse(out)


@endpoint("GET")
def staff_money_statement(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """?month=YYYY-MM: that month's statement, read from the ledger. Amounts only, no patient."""
    org = _org(auth)
    _authorize(auth, "read:billing", organization_public_id=org)
    with tenant_transaction():
        out = billing.money.statement(org, request.GET.get("month", ""), _clock(org))
    return JsonResponse(out)


@endpoint("GET")
def staff_ledger_journal(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The journal, newest first. Filters: ?invoice=<id> ?person=<id> ?kind= ?since=YYYY-MM-DD
    ?until=YYYY-MM-DD; ?limit= up to 500; ?before=LE-000123 for the next older page (the answer's
    `next_before` is that number, or null at the end)."""
    org = _org(auth)
    _authorize(auth, "read:billing", organization_public_id=org)
    q = request.GET
    raw = q.get("limit", "100")
    limit = int(raw) if raw.isdigit() else 100
    person = q.get("person", "")[:22]
    if person:                       # one patient's entries: only a patient this login may read
        _authorize(auth, "read:billing", organization_public_id=org, subject_ref=person)
    numbers = {c["public_id"]: c["claim_no"] for c in _claims(auth, org)}
    with tenant_transaction():
        rows, more = billing.ledger.journal(
            org, q.get("invoice", "")[:22], limit, person_ref=person, kind=q.get("kind", ""),
            since=q.get("since", ""), until=q.get("until", ""), before=q.get("before", ""))
        labels = trust.actor_labels()
    for row in rows:
        row["claim_number"] = (
            numbers.get(row["document_ref"], "") if row["kind"].startswith("claim_") else "")
        row["by"] = "System" if row["actor_ref"] == "system" else labels.get(row["actor_ref"], "")
    _add_names(auth, [ln for row in rows for ln in row["lines"]], "person_ref")
    return JsonResponse({"entries": rows, "next_before": more})


@endpoint("POST")
def staff_ledger_history(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Bring bills issued before the ledger existed, and claims not posted yet, into it (the
    clinic administrator only).
    Safe to repeat: what is already in the ledger is skipped."""
    org = _org(auth)
    if "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "write:billing", organization_public_id=org)
    claims = _claims(auth, org)
    with tenant_transaction():
        done = billing.bring_into_ledger(org, claims, actor_public_id=auth.actor_public_id)
    return JsonResponse(done)


@endpoint("POST")
def staff_ledger_apply(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Settle an issued bill from the same patient's held money: {invoice}. Staff act; the whole
    amount left to pay is taken, so there is nothing to type."""
    org = _org(auth)
    body = json_body(request)
    decision = _authorize(auth, "write:billing", organization_public_id=org)
    with tenant_transaction():
        done = billing.apply_held(invoice_ref=text(body, "invoice"), organization_ref=org,
                                  actor_public_id=auth.actor_public_id, decision=decision)
    _add_names(auth, [done], "person_ref")
    return JsonResponse({"invoice": done})


@endpoint("POST")
def staff_ledger_refund(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Record that held money was given back, elsewhere: {person, currency, amount_minor,
    reference}. The clinic administrator (R13) only."""
    org = _org(auth)
    if "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    body = json_body(request)
    person = text(body, "person")
    decision = _authorize(auth, "write:billing", organization_public_id=org, subject_ref=person)
    with tenant_transaction():
        done = billing.refund_held(
            organization_ref=org, person_ref=person, currency=text(body, "currency"),
            amount_minor=body.get("amount_minor"), reference=text(body, "reference"),
            actor_public_id=auth.actor_public_id, decision=decision)
    return JsonResponse(done)
