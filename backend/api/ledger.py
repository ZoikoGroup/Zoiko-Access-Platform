"""The staff "Ledger" screen (DEV-572): the double-entry ledger behind a clinic's bills.

Read: who owes what, the trial balance, the journal, and the checks that compare the ledger with
the bills. Staff who may read billing see it; bringing earlier bills into the ledger is the clinic
administrator's (R13) act, and is recorded.
"""
from __future__ import annotations

from django.http import HttpRequest, HttpResponse, JsonResponse

from foundation.cell_context import tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from modules.billing import api as billing
from modules.trust import api as trust

from .support import endpoint, json_body, text
from .views import _add_names, _authorize, _staff_only


def _org(auth: trust.Authenticated) -> str:
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


@endpoint("GET")
def staff_ledger(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The checks, the trial balance and what each patient owes or has paid that matched no bill."""
    org = _org(auth)
    _authorize(auth, "read:billing", organization_public_id=org)
    with tenant_transaction():
        checks = billing.ledger.reconcile(org)
        trial = billing.ledger.trial_balance(org)
        owed = billing.ledger.balances(org)
    _add_names(auth, owed, "person_ref")
    return JsonResponse({"checks": checks, "trial_balance": trial, "balances": owed,
                         "can_post_history": "R13" in auth.roles})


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
    with tenant_transaction():
        rows, more = billing.ledger.journal(
            org, q.get("invoice", "")[:22], limit, person_ref=person, kind=q.get("kind", ""),
            since=q.get("since", ""), until=q.get("until", ""), before=q.get("before", ""))
        labels = trust.actor_labels()
    for row in rows:
        row["by"] = "System" if row["actor_ref"] == "system" else labels.get(row["actor_ref"], "")
    _add_names(auth, [ln for row in rows for ln in row["lines"]], "person_ref")
    return JsonResponse({"entries": rows, "next_before": more})


@endpoint("POST")
def staff_ledger_history(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Bring bills issued before the ledger existed into it (the clinic administrator only).
    Safe to repeat: what is already in the ledger is skipped."""
    org = _org(auth)
    if "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "write:billing", organization_public_id=org)
    with tenant_transaction():
        done = billing.ledger.post_history(org, actor_public_id=auth.actor_public_id)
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
