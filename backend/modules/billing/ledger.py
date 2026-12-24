"""The ledger behind a clinic's bills (DEV-572): double entry, append-only, in whole minor units.

Every change to money posts ONE balanced entry, in the same transaction as the change itself, so
the ledger and the bills can never disagree for long:

  a bill issued          Dr owed by the patient        Cr fees for services
  a credit note          Dr reduced by credit notes    Cr owed by the patient
  a bill cancelled       Dr fees for services          Cr owed by the patient   (only if issued)
  paid at the desk       Dr payments taken by clinic   Cr owed by the patient
  paid online            Dr online payments            Cr owed by the patient
  paid online, but the bill had changed meanwhile
                         Dr online payments            Cr payments not matched to a bill
  held money applied to a bill
                         Dr payments not matched       Cr owed by the patient
  held money given back (recorded; the clinic returned it elsewhere)
                         Dr payments not matched       Cr online payments
  an insurer approves a claim (DEV-577)
                         Dr owed by insurers           Cr income from insurer claims
  the insurer pays it    Dr payments taken by clinic   Cr owed by insurers
                         (paying less than approved reduces the claim income by the difference)

  an approved claim that covers a patient's bill (DEV-578)
                         Dr owed by insurers           Cr owed by the patient
                         (anything approved beyond what the bill has left is claim income)

A claim sent without naming a bill has income of its own: if that visit was also billed to the
patient, it appears in both. If the insurer then pays less than it approved, the difference comes
out of claim income; it is never put back on the patient.

`document_ref` names what caused an entry (the invoice, the credit note, the payment), so the same
event can never be posted twice. Nothing is ever changed or deleted: a correction is a new entry.

Reading: who owes what, the trial balance (every account's debits and credits, which must agree),
the journal, and `reconcile`, which compares the ledger with the bills and says what disagrees.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import F, OuterRef, Q, QuerySet, Subquery, Sum

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.api import AuditOutcome, record

from .models import (
    CreditNote,
    Invoice,
    InvoiceStatus,
    LedgerAccount,
    LedgerEntry,
    LedgerLine,
    PaymentAttempt,
)

A = LedgerAccount
DESK, ONLINE = "desk", "online"
_CURRENCY = re.compile(r"^[A-Z]{3}$")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _next_number() -> str:
    last = LedgerEntry.objects.filter(**_scope()).order_by("-number").values_list(
        "number", flat=True).first()
    n = int(last.split("-")[1]) + 1 if last else 1
    return f"LE-{n:06d}"


def _post(
    *, kind: str, inv: Invoice | None, document_ref: str, lines: list[tuple[str, str, int, int]],
    actor: str, when: dt.datetime, organization_ref: str = "", currency: str = "",
) -> bool:
    """Write one balanced entry. Lines are (account, person, debit, credit). Returns False when
    this document was already posted for this kind (a harmless repeat). Call inside the
    transaction that made the change."""
    debit = sum(line[2] for line in lines)
    credit = sum(line[3] for line in lines)
    if debit != credit or debit <= 0:
        raise ValueError(f"an unbalanced ledger entry ({kind}: {debit} against {credit})")
    scope = _scope()
    org = inv.organization_ref if inv else organization_ref     # an entry with no bill names both
    money = inv.currency if inv else currency
    if not _CURRENCY.match(money or ""):                        # DEV-739: never write a bad unit
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["currency"])
    if LedgerEntry.objects.filter(kind=kind, document_ref=document_ref, **scope).exists():
        return False
    for _ in range(5):
        try:
            with transaction.atomic():
                entry = LedgerEntry.objects.create(
                    organization_ref=org, number=_next_number(), kind=kind,
                    invoice_ref=inv.public_id if inv else "", document_ref=document_ref,
                    currency=money,
                    posted_at=when, actor_ref=actor, **scope)
                LedgerLine.objects.bulk_create([
                    LedgerLine(entry=entry, account=account, person_ref=person,
                               debit_minor=dr, credit_minor=cr, **scope)
                    for account, person, dr, cr in lines])
            return True
        except IntegrityError:
            if LedgerEntry.objects.filter(kind=kind, document_ref=document_ref, **scope).exists():
                return False                              # someone posted it at the same moment
            continue                                      # another entry took the number
    raise ZoikoError(ErrorCode.CONFLICT_VERSION)


# ------------------------------------------------------------------ posting (called by billing)
def on_issued(inv: Invoice, actor: str, when: dt.datetime) -> None:
    _post(kind="issued", inv=inv, document_ref=inv.public_id, actor=actor, when=when, lines=[
        (A.PATIENT_RECEIVABLE, inv.person_ref, inv.total_minor, 0),
        (A.REVENUE, "", 0, inv.total_minor)])


def on_credit_note(inv: Invoice, note: CreditNote, actor: str, when: dt.datetime) -> None:
    _post(kind="credit_note", inv=inv, document_ref=note.number, actor=actor, when=when, lines=[
        (A.ADJUSTMENTS, "", note.amount_minor, 0),
        (A.PATIENT_RECEIVABLE, inv.person_ref, 0, note.amount_minor)])


def on_cancelled(inv: Invoice, was_issued: bool, actor: str, when: dt.datetime) -> None:
    """A draft never reached the ledger, so cancelling one posts nothing."""
    if not was_issued:
        return
    _post(kind="cancelled", inv=inv, document_ref=inv.public_id, actor=actor, when=when, lines=[
        (A.REVENUE, "", inv.total_minor, 0),
        (A.PATIENT_RECEIVABLE, inv.person_ref, 0, inv.total_minor)])


def on_paid(inv: Invoice, method: str, reference: str, amount: int, actor: str,
            when: dt.datetime) -> None:
    cash = A.CASH_ONLINE if method == ONLINE else A.CASH_DESK
    _ = reference                                       # kept on the bill (payment_ref)
    _post(kind="paid", inv=inv, document_ref=inv.public_id, actor=actor, when=when,
          lines=[(cash, "", amount, 0), (A.PATIENT_RECEIVABLE, inv.person_ref, 0, amount)])


def on_unmatched(inv: Invoice, attempt: PaymentAttempt, actor: str, when: dt.datetime) -> None:
    """Money arrived for a bill that changed meanwhile (cancelled, credited or paid another way).
    It is kept apart, against the patient, for the clinic to apply or refund: never guessed."""
    _post(kind="unmatched", inv=inv, document_ref=attempt.public_id, actor=actor, when=when,
          lines=[(A.CASH_ONLINE, "", attempt.amount_minor, 0),
                 (A.UNAPPLIED, inv.person_ref, 0, attempt.amount_minor)])


def held(organization_ref: str, person_ref: str, currency: str) -> int:
    """Money of this patient's that matched no bill and is still held (never negative)."""
    row = (_lines(organization_ref)
           .filter(account=A.UNAPPLIED, person_ref=person_ref, entry__currency=currency)
           .aggregate(debit=Sum("debit_minor"), credit=Sum("credit_minor")))
    return max((row["credit"] or 0) - (row["debit"] or 0), 0)


def on_applied(inv: Invoice, amount: int, actor: str, when: dt.datetime) -> None:
    """Held money of the patient's settles this bill (DEV-572 part 2)."""
    _post(kind="applied", inv=inv, document_ref=inv.public_id, actor=actor, when=when,
          lines=[(A.UNAPPLIED, inv.person_ref, amount, 0),
                 (A.PATIENT_RECEIVABLE, inv.person_ref, 0, amount)])


def on_refunded(organization_ref: str, person_ref: str, currency: str, amount: int,
                reference: str, actor: str, when: dt.datetime) -> bool:
    """Held money was given back by the clinic, elsewhere; `reference` names that payment."""
    return _post(kind="refunded", inv=None, organization_ref=organization_ref, currency=currency,
                 document_ref=f"{person_ref}:{reference}", actor=actor, when=when,
                 lines=[(A.UNAPPLIED, person_ref, amount, 0), (A.CASH_ONLINE, "", 0, amount)])


# ------------------------------------------------------------------ insurer claims (DEV-577)
CLAIM_KINDS = ("claim_approved", "claim_paid")


def _claim_entries(claim: dict[str, Any]) -> list[tuple[str, dt.datetime, list[Any]]]:
    """The entries a claim should have by now: (kind, when, lines). `claim` is what the claim
    module's `money_facts` gives. A claim approved for nothing and paid nothing has none."""
    person, approved = claim["person_ref"], claim["approved_minor"]
    out: list[tuple[str, dt.datetime, list[Any]]] = []
    if approved > 0:
        out.append(("claim_approved", claim["decided_at"], [
            (A.INSURER_RECEIVABLE, person, approved, 0), (A.CLAIM_REVENUE, "", 0, approved)]))
    if claim["state"] == "paid":
        paid = claim["paid_minor"]
        lines = [(A.CASH_DESK, "", paid, 0),
                 (A.CLAIM_REVENUE, "", max(approved - paid, 0), 0),
                 (A.INSURER_RECEIVABLE, person, 0, approved),
                 (A.CLAIM_REVENUE, "", 0, max(paid - approved, 0))]
        lines = [line for line in lines if line[2] or line[3]]
        if lines:
            out.append(("claim_paid", claim["paid_at"] or claim["decided_at"], lines))
    return out


def on_claim_covers_bill(inv: Invoice, claim: dict[str, Any], share: int, actor: str) -> bool:
    """The approval of a claim that covers `share` of a patient's bill. False if already posted."""
    approved = claim["approved_minor"]
    lines = [(A.INSURER_RECEIVABLE, inv.person_ref, approved, 0),
             (A.PATIENT_RECEIVABLE, inv.person_ref, 0, share),
             (A.CLAIM_REVENUE, "", 0, approved - share)]
    return _post(kind="claim_approved", inv=inv, document_ref=claim["public_id"], actor=actor,
                 when=claim["decided_at"], lines=[x for x in lines if x[2] or x[3]])


def sync_claim(organization_ref: str, claim: dict[str, Any], *, actor: str = "system") -> int:
    """Post whatever of this claim is not in the ledger yet. Safe to repeat. Returns how many
    entries were written. Call inside a transaction of the clinic that sent the claim."""
    written = 0
    for kind, when, lines in _claim_entries(claim):
        written += _post(kind=kind, inv=None, organization_ref=organization_ref,
                         currency=claim["currency"], document_ref=claim["public_id"],
                         actor=actor, when=when, lines=lines)
    return written


def insurers_owe(organization_ref: str) -> dict[str, int]:
    """Claim id to what the insurer still owes on it, for claims with something outstanding."""
    rows = (_lines(organization_ref).filter(account=A.INSURER_RECEIVABLE)
            .values("entry__document_ref")
            .annotate(debit=Sum("debit_minor"), credit=Sum("credit_minor")))
    found = {r["entry__document_ref"]: (r["debit"] or 0) - (r["credit"] or 0) for r in rows}
    return {ref: owed for ref, owed in found.items() if owed}


def _claim_problems(organization_ref: str, claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    posted: dict[str, set[str]] = defaultdict(set)
    elsewhere: set[str] = set()
    for ref, kind, org in LedgerEntry.objects.filter(kind__in=CLAIM_KINDS, **_scope()).values_list(
            "document_ref", "kind", "organization_ref"):
        if org == organization_ref:
            posted[ref].add(kind)
        else:
            elsewhere.add(ref)          # an older claim another site already brought in
    owed = insurers_owe(organization_ref)
    problems: list[dict[str, Any]] = []
    missing = 0
    for claim in claims:
        ref = claim["public_id"]
        if ref in elsewhere:
            continue
        if {kind for kind, _, _ in _claim_entries(claim)} - posted[ref]:
            missing += 1
            continue
        want = claim["approved_minor"] if claim["state"] == "approved" else 0
        if owed.get(ref, 0) != want:
            problems.append({"kind": "claim_mismatch", "number": claim["claim_no"],
                             "expected_minor": want, "ledger_minor": owed.get(ref, 0),
                             "currency": claim["currency"]})
    if missing:
        problems.append({"kind": "claims_not_in_ledger", "count": missing,
                         "text": "Approved or paid claims that are not in the ledger yet."})
    return problems


# ------------------------------------------------------------------ reading
def _quarantine_q(organization_ref: str) -> QuerySet[LedgerEntry]:
    """Entries whose money cannot be trusted (DEV-739, H-04): a currency that is not a three-letter
    code, or one that differs from the currency of the bill the entry is for. They are left out of
    every total and shown as a check, never mixed in with the rest."""
    bill = (Invoice.objects.filter(public_id=OuterRef("invoice_ref"), **_scope())
            .values("currency")[:1])
    return (LedgerEntry.objects.filter(organization_ref=organization_ref, **_scope())
            .annotate(bill_currency=Subquery(bill))
            .filter(~Q(currency__regex=r"^[A-Z]{3}$")
                    | (Q(bill_currency__isnull=False) & ~Q(bill_currency=F("currency")))))


def quarantined(organization_ref: str) -> list[dict[str, Any]]:
    """The entries held apart, oldest first, with why (`unknown` currency or `differs` from the
    bill's)."""
    rows = _quarantine_q(organization_ref).order_by("number")[:200]
    return [{"number": e.number, "entry_kind": e.kind, "currency": e.currency,
             "bill_currency": getattr(e, "bill_currency", None) or "",
             "reason": "unknown" if not _CURRENCY.match(e.currency or "") else "differs"}
            for e in rows]


def _lines(organization_ref: str) -> Any:
    return (LedgerLine.objects.filter(entry__organization_ref=organization_ref, **_scope())
            .exclude(entry_id__in=_quarantine_q(organization_ref).values("pk")))


def trial_balance(organization_ref: str) -> dict[str, Any]:
    """Every account's total debits and credits, per currency. `balanced` is the ledger's own
    check: in double entry, all debits equal all credits."""
    rows = (_lines(organization_ref).values("entry__currency", "account")
            .annotate(debit=Sum("debit_minor"), credit=Sum("credit_minor")))
    by_currency: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_currency[r["entry__currency"]].append({
            "account": r["account"], "name": A(r["account"]).label,
            "debit_minor": r["debit"] or 0, "credit_minor": r["credit"] or 0,
            "balance_minor": (r["debit"] or 0) - (r["credit"] or 0)})
    out = []
    for currency, accounts in sorted(by_currency.items()):
        accounts.sort(key=lambda a: list(A.values).index(a["account"]))
        debit = sum(a["debit_minor"] for a in accounts)
        credit = sum(a["credit_minor"] for a in accounts)
        out.append({"currency": currency, "accounts": accounts, "debit_minor": debit,
                    "credit_minor": credit, "balanced": debit == credit})
    return {"currencies": out, "balanced": all(c["balanced"] for c in out)}


def balances(organization_ref: str) -> list[dict[str, Any]]:
    """Per patient and currency: what they owe on bills, and money of theirs not matched to a bill
    (to apply or refund). Only patients with something either way."""
    rows = (_lines(organization_ref)
            .filter(account__in=[A.PATIENT_RECEIVABLE, A.UNAPPLIED])
            .values("person_ref", "entry__currency", "account")
            .annotate(debit=Sum("debit_minor"), credit=Sum("credit_minor")))
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        key = (r["person_ref"], r["entry__currency"])
        item = found.setdefault(key, {"person_ref": key[0], "currency": key[1], "owed_minor": 0,
                                      "unapplied_minor": 0})
        net = (r["debit"] or 0) - (r["credit"] or 0)
        if r["account"] == A.PATIENT_RECEIVABLE:
            item["owed_minor"] += net                    # negative: the clinic owes them
        else:
            item["unapplied_minor"] += -net              # held for them
    return sorted((i for i in found.values() if i["owed_minor"] or i["unapplied_minor"]),
                  key=lambda i: (-i["owed_minor"], i["person_ref"]))


def entry_dict(e: LedgerEntry) -> dict[str, Any]:
    return {
        "public_id": e.public_id, "number": e.number, "kind": e.kind, "invoice_ref": e.invoice_ref,
        "document_ref": e.document_ref, "currency": e.currency,
        "posted_at": e.posted_at.isoformat(), "actor_ref": e.actor_ref,
        "lines": [{"account": ln.account, "name": A(ln.account).label, "person_ref": ln.person_ref,
                   "debit_minor": ln.debit_minor, "credit_minor": ln.credit_minor}
                  for ln in e.lines.all()],
    }


KINDS = ("issued", "credit_note", "cancelled", "paid", "unmatched", "applied", "refunded",
         *CLAIM_KINDS)
_NUMBER = re.compile(r"^LE-\d{6,}$")


def _day(value: str, field: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field]) from None


def journal(
    organization_ref: str, invoice_ref: str = "", limit: int = 100, *, person_ref: str = "",
    kind: str = "", since: str = "", until: str = "", before: str = "",
) -> tuple[list[dict[str, Any]], str | None]:
    """Entries in the order they were written, newest first, with their lines. Filter by bill,
    by patient (an entry with a line for them), by kind and by day (`since` and `until` are
    dates, both included). `before` is an entry number: only older entries come back. Returns the
    entries and, when more are waiting, the number to pass as `before` to get them."""
    if kind and kind not in KINDS:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["kind"])
    if before and not _NUMBER.match(before):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["before"])
    rows = LedgerEntry.objects.filter(organization_ref=organization_ref, **_scope())
    if invoice_ref:
        rows = rows.filter(invoice_ref=invoice_ref)
    if person_ref:
        rows = rows.filter(lines__person_ref=person_ref).distinct()
    if kind:
        rows = rows.filter(kind=kind)
    if since:
        rows = rows.filter(posted_at__gte=dt.datetime.combine(
            _day(since, "since"), dt.time.min, tzinfo=dt.timezone.utc))
    if until:
        rows = rows.filter(posted_at__lt=dt.datetime.combine(
            _day(until, "until") + dt.timedelta(days=1), dt.time.min, tzinfo=dt.timezone.utc))
    if before:
        rows = rows.filter(number__lt=before)
    size = max(1, min(limit, 500))
    found = list(rows.prefetch_related("lines").order_by("-number")[: size + 1])
    more = len(found) > size
    shown = found[:size]
    numbers = dict(Invoice.objects.filter(
        public_id__in={e.invoice_ref for e in shown if e.invoice_ref}, **_scope(),
    ).values_list("public_id", "number"))
    out = [{**entry_dict(e), "invoice_number": numbers.get(e.invoice_ref, "")} for e in shown]
    return out, (shown[-1].number if more and shown else None)


def _expected(inv: Invoice, credits: list[CreditNote]) -> int:
    """What the patient should owe on this bill, from the bill itself."""
    if inv.issued_at is None:
        return 0                                         # a draft (or a draft cancelled)
    credited = sum(c.amount_minor for c in credits)
    if inv.status == InvoiceStatus.ISSUED:
        return inv.total_minor - credited - inv.insurer_minor
    if inv.status == InvoiceStatus.PAID:
        after = sum(c.amount_minor for c in credits if inv.paid_at and c.created_at > inv.paid_at)
        return -after - inv.insurer_back_minor
    # cancelled after it was issued: nothing owed, unless it had been paid (then it is owed back)
    return -inv.total_minor if inv.paid_at else 0


def reconcile(organization_ref: str, claims: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Compare the ledger with the bills, the payments and (when given) the insurer claims. Each
    problem names the bill, payment or claim and what disagrees; an empty list means they agree."""
    scope = _scope()
    problems: list[dict[str, Any]] = []
    tb = trial_balance(organization_ref)
    if not tb["balanced"]:
        problems.append({"kind": "unbalanced", "text": "Debits and credits do not agree."})
    posted: dict[str, int] = defaultdict(int)
    for r in (_lines(organization_ref).filter(account=A.PATIENT_RECEIVABLE)
              .values("entry__invoice_ref").annotate(debit=Sum("debit_minor"),
                                                     credit=Sum("credit_minor"))):
        posted[r["entry__invoice_ref"]] = (r["debit"] or 0) - (r["credit"] or 0)
    with_entries = set(LedgerEntry.objects.filter(
        organization_ref=organization_ref, kind="issued", **scope)
        .values_list("invoice_ref", flat=True))
    credits: dict[Any, list[CreditNote]] = defaultdict(list)
    for c in CreditNote.objects.filter(invoice__organization_ref=organization_ref, **scope):
        credits[c.invoice_id].append(c)
    not_in_ledger = 0
    for inv in Invoice.objects.filter(organization_ref=organization_ref, **scope):
        want = _expected(inv, credits[inv.id])
        if inv.issued_at is not None and inv.public_id not in with_entries:
            not_in_ledger += 1
            continue
        have = posted.get(inv.public_id, 0)
        if have != want:
            problems.append({"kind": "invoice_mismatch", "invoice_ref": inv.public_id,
                             "number": inv.number, "expected_minor": want, "ledger_minor": have,
                             "currency": inv.currency})
    if not_in_ledger:
        problems.append({"kind": "not_in_ledger", "count": not_in_ledger,
                         "text": "Bills issued before the ledger was switched on."})
    paid_bills = set(LedgerEntry.objects.filter(
        organization_ref=organization_ref, kind="paid", **scope)
        .values_list("invoice_ref", flat=True))
    unmatched = set(LedgerEntry.objects.filter(
        organization_ref=organization_ref, kind="unmatched", **scope)
        .values_list("document_ref", flat=True))
    for a in PaymentAttempt.objects.select_related("invoice").filter(
            invoice__organization_ref=organization_ref, status="succeeded", **scope):
        settled_it = a.invoice.payment_ref == a.provider_ref and a.invoice.public_id in paid_bills
        if not settled_it and a.public_id not in unmatched:
            problems.append({"kind": "payment_not_posted", "payment_ref": a.public_id,
                             "number": a.invoice.number, "amount_minor": a.amount_minor,
                             "currency": a.currency})
    for q in quarantined(organization_ref):
        problems.append({"kind": "quarantined", **q})
    problems += _claim_problems(organization_ref, claims or [])
    return {"ok": not problems, "problems": problems, "balanced": tb["balanced"]}


# ------------------------------------------------------------------ bills from before the ledger
def post_history(organization_ref: str, *, actor_public_id: str) -> dict[str, int]:
    """Bring bills issued before the ledger existed into it, from what the bills themselves record
    (issue, credit notes, payment, cancellation, and payments that matched no bill), at the time
    each happened. Safe to repeat: anything already posted is skipped. Returns how many entries
    were written. Call inside a transaction."""
    scope = _scope()
    written = 0
    succeeded = {a.provider_ref: a for a in PaymentAttempt.objects.filter(
        invoice__organization_ref=organization_ref, status="succeeded", **scope)
        .exclude(provider_ref="")}
    for inv in (Invoice.objects.select_for_update()
                .filter(organization_ref=organization_ref, issued_at__isnull=False, **scope)
                .order_by("issued_at")):
        issued_at = inv.issued_at or inv.created_at      # the filter above: never None
        written += _post(kind="issued", inv=inv, document_ref=inv.public_id, actor="system",
                         when=issued_at, lines=[
                             (A.PATIENT_RECEIVABLE, inv.person_ref, inv.total_minor, 0),
                             (A.REVENUE, "", 0, inv.total_minor)])
        notes = list(CreditNote.objects.filter(invoice=inv, **scope).order_by("created_at"))
        before_payment = sum(c.amount_minor for c in notes
                             if inv.paid_at is None or c.created_at <= inv.paid_at)
        settled_from_held = LedgerEntry.objects.filter(
            kind="applied", document_ref=inv.public_id, **scope).exists()
        paid_amount = inv.total_minor - before_payment - inv.insurer_minor
        if (inv.paid_at is not None and inv.payment_ref and not settled_from_held
                and paid_amount > 0):        # nothing was paid on a bill a claim covered fully
            online = inv.payment_ref in succeeded
            written += _post(
                kind="paid", inv=inv, document_ref=inv.public_id, actor="system",
                when=inv.paid_at, lines=[
                    (A.CASH_ONLINE if online else A.CASH_DESK, "", paid_amount, 0),
                    (A.PATIENT_RECEIVABLE, inv.person_ref, 0, paid_amount)])
        for c in notes:
            written += _post(kind="credit_note", inv=inv, document_ref=c.number, actor="system",
                             when=c.created_at, lines=[
                                 (A.ADJUSTMENTS, "", c.amount_minor, 0),
                                 (A.PATIENT_RECEIVABLE, inv.person_ref, 0, c.amount_minor)])
        if inv.status == InvoiceStatus.VOID:
            written += _post(kind="cancelled", inv=inv, document_ref=inv.public_id, actor="system",
                             when=inv.updated_at, lines=[
                                 (A.REVENUE, "", inv.total_minor, 0),
                                 (A.PATIENT_RECEIVABLE, inv.person_ref, 0, inv.total_minor)])
    paid_refs = set(Invoice.objects.filter(organization_ref=organization_ref, **scope)
                    .exclude(payment_ref="").values_list("payment_ref", flat=True))
    for ref, a in succeeded.items():
        if ref not in paid_refs:                            # money that matched no bill
            inv = Invoice.objects.get(pk=a.invoice_id, **scope)
            written += _post(kind="unmatched", inv=inv, document_ref=a.public_id, actor="system",
                             when=a.updated_at, lines=[
                                 (A.CASH_ONLINE, "", a.amount_minor, 0),
                                 (A.UNAPPLIED, inv.person_ref, 0, a.amount_minor)])
    record(actor_ref=actor_public_id, action="billing.ledger_history_posted",
           object_type="organization", object_ref=organization_ref, outcome=AuditOutcome.ALLOWED,
           reason_code=str(written))
    return {"entries_written": written}
