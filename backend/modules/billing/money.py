"""The money overview and the monthly statement (DEV-579). Read only.

Totals and statements are read from the ledger (ledger.py); how long things have waited is read
from the bills and the claims. All amounts are whole minor units, one set per currency. A month
runs midnight to midnight on the clinic's own clock.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from typing import Any
from zoneinfo import ZoneInfo

from django.db.models import Sum

from foundation.errors import ErrorCode, ZoikoError

from . import ledger
from .models import CreditNote, Invoice, InvoiceStatus, LedgerAccount

A = LedgerAccount
_MONTH = re.compile(r"^(20\d\d)-(0[1-9]|1[0-2])$")
LISTED = 10                                   # how many of the longest-waiting are named
BILL_AGES = (("not_due", 0), ("1_30", 30), ("31_60", 60), ("61_90", 90), ("over_90", None))
CLAIM_AGES = (("0_30", 30), ("31_60", 60), ("61_90", 90), ("over_90", None))
# Per account: which side is "more of it" (+1 debit, -1 credit).
_SIDE = {A.PATIENT_RECEIVABLE: 1, A.INSURER_RECEIVABLE: 1, A.UNAPPLIED: -1}
_CASH = (A.CASH_DESK, A.CASH_ONLINE)
_INCOME = (A.REVENUE, A.ADJUSTMENTS, A.CLAIM_REVENUE)


def month_bounds(month: str, zone: ZoneInfo) -> tuple[dt.datetime, dt.datetime]:
    found = _MONTH.match(month or "")
    if not found:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["month"])
    year, number = int(found[1]), int(found[2])
    start = dt.datetime(year, number, 1, tzinfo=zone)
    end = dt.datetime(year + number // 12, number % 12 + 1, 1, tzinfo=zone)
    return start, end


def _sums(rows: Any, *by: str) -> list[dict[str, Any]]:
    return list(rows.values(*by).annotate(debit=Sum("debit_minor"), credit=Sum("credit_minor")))


def _net(row: dict[str, Any]) -> int:
    return int(row["debit"] or 0) - int(row["credit"] or 0)


def _received(rows: Any) -> dict[str, dict[str, int]]:
    """Money in and out in these ledger lines, per currency, by where it came from."""
    out: dict[str, dict[str, int]] = defaultdict(
        lambda: {"desk": 0, "online": 0, "insurers": 0, "given_back": 0, "total": 0})
    for r in _sums(rows.filter(account__in=_CASH), "entry__currency", "entry__kind", "account"):
        if r["entry__kind"] == "refunded":
            where = "given_back"
        elif r["entry__kind"] == "claim_paid":
            where = "insurers"
        else:
            where = "online" if r["account"] == A.CASH_ONLINE else "desk"
        amount = _net(r)
        item = out[r["entry__currency"]]
        item[where] += -amount if where == "given_back" else amount
        item["total"] += amount
    return out


def statement(organization_ref: str, month: str, zone: ZoneInfo) -> dict[str, Any]:
    """One month: for what patients owe, what insurers owe and money held, the opening amount,
    each kind of change and the closing amount; the money received; and the income."""
    start, end = month_bounds(month, zone)
    lines = ledger._lines(organization_ref)
    before = lines.filter(entry__posted_at__lt=start)
    within = lines.filter(entry__posted_at__gte=start, entry__posted_at__lt=end)
    opening: dict[tuple[str, str], int] = defaultdict(int)
    for r in _sums(before.filter(account__in=list(_SIDE)), "entry__currency", "account"):
        opening[(r["entry__currency"], r["account"])] = _net(r) * _SIDE[A(r["account"])]
    moved: dict[tuple[str, str], dict[str, int]] = defaultdict(dict)
    for r in _sums(within.filter(account__in=list(_SIDE)),
                   "entry__currency", "account", "entry__kind"):
        amount = _net(r) * _SIDE[A(r["account"])]
        if amount:
            moved[(r["entry__currency"], r["account"])][r["entry__kind"]] = amount
    income: dict[str, dict[str, int]] = defaultdict(
        lambda: {"billed": 0, "reduced": 0, "claims": 0, "total": 0})
    for r in _sums(within.filter(account__in=_INCOME), "entry__currency", "account"):
        earned = -_net(r)                                 # income grows on the credit side
        item = income[r["entry__currency"]]
        key = {A.REVENUE: "billed", A.ADJUSTMENTS: "reduced", A.CLAIM_REVENUE: "claims"}
        item[key[A(r["account"])]] += earned
        item["total"] += earned
    received = _received(within)
    currencies = sorted({c for c, _ in opening} | {c for c, _ in moved} | set(income)
                        | set(received))
    out = []
    for currency in currencies:
        parts = {}
        for name, account in (("patients", A.PATIENT_RECEIVABLE),
                              ("insurers", A.INSURER_RECEIVABLE), ("held", A.UNAPPLIED)):
            first = opening.get((currency, account), 0)
            changes = moved.get((currency, account), {})
            parts[name] = {
                "opening_minor": first,
                "changes": [{"kind": k, "amount_minor": changes[k]}
                            for k in ledger.KINDS if k in changes],
                "closing_minor": first + sum(changes.values()),
            }
        out.append({"currency": currency, **parts,
                    "received": dict(received[currency]), "income": dict(income[currency])})
    return {"month": month, "from": start.date().isoformat(),
            "to": (end - dt.timedelta(days=1)).date().isoformat(), "currencies": out}


def _age(days: int, ages: tuple[tuple[str, int | None], ...]) -> str:
    return next(name for name, upto in ages if upto is None or days <= upto)


def overview(
    organization_ref: str, claims: list[dict[str, Any]], zone: ZoneInfo, now: dt.datetime,
) -> dict[str, Any]:
    """Where the money stands today: totals, what has waited how long, and the longest waits.
    `claims` is what the claim module's `money_facts` gives for this site."""
    scope = ledger._scope()
    today = now.astimezone(zone).date()
    start, end = month_bounds(f"{today:%Y-%m}", zone)
    lines = ledger._lines(organization_ref)
    totals: dict[str, dict[str, int]] = defaultdict(
        lambda: {"patients_owe_minor": 0, "to_give_back_minor": 0, "insurers_owe_minor": 0,
                 "held_minor": 0, "received_month_minor": 0})
    for r in _sums(lines.filter(account__in=list(_SIDE)),
                   "entry__currency", "account", "person_ref"):
        amount, item = _net(r), totals[r["entry__currency"]]
        if r["account"] == A.PATIENT_RECEIVABLE:  # one patient's credit never hides another's debt
            item["patients_owe_minor" if amount > 0 else "to_give_back_minor"] += abs(amount)
        elif r["account"] == A.INSURER_RECEIVABLE:
            item["insurers_owe_minor"] += amount
        else:
            item["held_minor"] += -amount
    month_lines = lines.filter(entry__posted_at__gte=start, entry__posted_at__lt=end)
    for currency, got in _received(month_lines).items():
        totals[currency]["received_month_minor"] = got["total"]

    bill_ages: dict[str, dict[str, dict[str, int]]] = defaultdict(
        lambda: {name: {"count": 0, "amount_minor": 0} for name, _ in BILL_AGES})
    open_bills = list(Invoice.objects.filter(
        organization_ref=organization_ref, status=InvoiceStatus.ISSUED, **scope))
    credited: dict[Any, int] = defaultdict(int)
    for note in CreditNote.objects.filter(invoice__in=open_bills, **scope):
        credited[note.invoice_id] += note.amount_minor
    late = []
    for inv in open_bills:
        due = inv.total_minor - credited[inv.pk] - inv.insurer_minor
        if due <= 0:
            continue
        days = (today - inv.due_on).days if inv.due_on else 0
        bucket = bill_ages[inv.currency][_age(days, BILL_AGES)]
        bucket["count"] += 1
        bucket["amount_minor"] += due
        if days > 0:
            late.append({"number": inv.number, "person_ref": inv.person_ref, "days": days,
                         "currency": inv.currency, "amount_minor": due})

    claim_ages: dict[str, dict[str, dict[str, int]]] = defaultdict(
        lambda: {name: {"count": 0, "amount_minor": 0} for name, _ in CLAIM_AGES})
    owed = ledger.insurers_owe(organization_ref)
    waiting = []
    for claim in claims:
        amount = owed.get(claim["public_id"], 0)
        if amount <= 0:
            continue
        days = max((today - claim["decided_at"].astimezone(zone).date()).days, 0)
        bucket = claim_ages[claim["currency"]][_age(days, CLAIM_AGES)]
        bucket["count"] += 1
        bucket["amount_minor"] += amount
        waiting.append({"claim_no": claim["claim_no"], "payer": claim["payer"],
                        "person_ref": claim["person_ref"], "days": days,
                        "currency": claim["currency"], "amount_minor": amount})

    def aged(found: dict[str, dict[str, dict[str, int]]]) -> list[dict[str, Any]]:
        return [{"currency": c, "ages": [{"age": a, **v} for a, v in found[c].items()]}
                for c in sorted(found)]

    def longest(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(rows, key=lambda r: (-r["days"], -r["amount_minor"]))[:LISTED]

    return {
        "today": today.isoformat(),
        "totals": [{"currency": c, **totals[c]} for c in sorted(totals)],
        "bill_ages": aged(bill_ages), "late_bills": longest(late), "late_bills_total": len(late),
        "claim_ages": aged(claim_ages), "waiting_claims": longest(waiting),
        "waiting_claims_total": len(waiting),
        "checks_to_look_at": len(ledger.reconcile(organization_ref, claims)["problems"]),
    }
