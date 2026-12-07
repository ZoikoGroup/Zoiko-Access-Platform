"""Fees, invoices and credit notes (docs GHE-17 WF-09, WF-10, WF-16): a clinic's billing RECORDS.

No money moves here and no card or bank detail is ever held: the specification says funds, cards
and payouts belong to licensed partners. A clinic records that it was paid (with the reference of a
payment it took elsewhere); the system keeps the ledger. Amounts are whole minor units (cents),
never decimals. There is no tax handling (DEV-139).
"""
from __future__ import annotations

from django.db import models

from foundation.models import CellScopedModel


class InvoiceStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    ISSUED = "issued", "Issued"
    PAID = "paid", "Marked as paid"
    VOID = "void", "Cancelled"


class FeeItem(CellScopedModel):
    """The price of one service at one clinic from a date. A new price is a new row: old invoices
    keep the price they were made with."""

    organization_ref = models.CharField(max_length=22)
    service_ref = models.CharField(max_length=22)
    currency = models.CharField(max_length=3)
    amount_minor = models.PositiveIntegerField()
    effective_from = models.DateField()
    created_by_ref = models.CharField(max_length=22)

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="billing_fee_scope_idx"),
            models.Index(fields=["organization_ref", "service_ref", "effective_from"],
                         name="billing_fee_lookup_idx"),
        ]


class Invoice(CellScopedModel):
    organization_ref = models.CharField(max_length=22)
    person_ref = models.CharField(max_length=22)              # the patient it is addressed to
    booking_ref = models.CharField(max_length=22, blank=True, default="")
    number = models.CharField(max_length=14)                  # INV-000001, per customer
    currency = models.CharField(max_length=3)
    lines = models.JSONField(default=list)                    # service_ref, name, quantity, unit
    total_minor = models.PositiveBigIntegerField()
    # What an insurer's approved claim covers (DEV-578): of what was still to pay, and of a bill the
    # patient had already paid (which the clinic then owes them back). Database defaults, so a
    # server still running the previous version can keep making bills.
    insurer_minor = models.PositiveBigIntegerField(default=0, db_default=0)
    insurer_back_minor = models.PositiveBigIntegerField(default=0, db_default=0)
    status = models.CharField(max_length=8, choices=InvoiceStatus.choices,
                              default=InvoiceStatus.DRAFT)
    due_on = models.DateField(null=True, blank=True)
    issued_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_ref = models.CharField(max_length=128, blank=True, default="")   # DEV-400: Stripe ids
    void_reason = models.CharField(max_length=24, blank=True, default="")
    created_by_ref = models.CharField(max_length=22)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "number"], name="billing_number_unique"),
        ]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="billing_inv_scope_idx"),
            models.Index(fields=["person_ref"], name="billing_inv_person_idx"),
            models.Index(fields=["organization_ref", "status"], name="billing_inv_org_idx"),
        ]


class CreditNote(CellScopedModel):
    """A reduction of an invoice, for a reason from a fixed list (never free text). Append-only. It
    records that the clinic reduced the bill; a refund is made by the clinic elsewhere."""

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="+")
    number = models.CharField(max_length=14)                  # CN-000001, per customer
    amount_minor = models.PositiveIntegerField()
    reason = models.CharField(max_length=24)
    created_by_ref = models.CharField(max_length=22)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "number"], name="billing_credit_unique"),
        ]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="billing_cn_scope_idx")]


class InvoiceEvent(CellScopedModel):
    """One step in an invoice's life, chained and append-only: created, issued, paid, cancelled,
    credit note. It holds no patient detail and no amount of money beyond what the invoice has."""

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="events")
    seq = models.PositiveIntegerField()
    kind = models.CharField(max_length=12)
    status_after = models.CharField(max_length=8)
    actor_ref = models.CharField(max_length=64)
    occurred_at = models.DateTimeField()
    prev_digest = models.CharField(max_length=64)
    record_digest = models.CharField(max_length=64)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["invoice", "seq"], name="billing_event_one_per_seq"),
        ]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="billing_ev_scope_idx")]


class PaymentAttempt(CellScopedModel):
    """One request to a payment provider to pay an invoice (DEV-139 skeleton; no provider chosen).

    References only: which invoice, which provider, the provider's own reference and our
    idempotency key. No card number, name or bank detail is ever stored; the provider collects
    those on its own pages. `attempts` counts how often we have asked the provider."""

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="+")
    provider = models.CharField(max_length=24)                # a provider's short code
    provider_ref = models.CharField(max_length=128, blank=True, default="")
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=10, default="pending")  # payments.PaymentStatus
    idempotency_key = models.CharField(max_length=64)
    attempts = models.PositiveIntegerField(default=0)
    started_by_ref = models.CharField(max_length=22)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "idempotency_key"],
                                    name="billing_payment_key_unique"),
        ]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="billing_pay_scope_idx"),
            models.Index(fields=["invoice", "status"], name="billing_pay_invoice_idx"),
        ]


class LedgerAccount(models.TextChoices):
    """The clinic's chart of accounts: few, fixed, and named in plain words (DEV-572)."""

    PATIENT_RECEIVABLE = "receivable.patient", "Owed by patients"
    REVENUE = "revenue.services", "Fees for services"
    ADJUSTMENTS = "revenue.adjustments", "Reduced by credit notes"
    CASH_DESK = "cash.desk", "Payments taken by the clinic"
    CASH_ONLINE = "cash.online", "Online payments (with the payment provider)"
    UNAPPLIED = "unapplied.payments", "Payments not matched to a bill"
    INSURER_RECEIVABLE = "receivable.insurer", "Owed by insurers"
    CLAIM_REVENUE = "revenue.claims", "Income from insurer claims"


class LedgerEntry(CellScopedModel):
    """One balanced posting (DEV-572): what happened to which bill, when, and by whom. Its lines
    always add up: total debits equal total credits. Append-only: a mistake is put right by a new
    entry, never by changing an old one. `document_ref` names what caused it (the invoice, the
    credit note or the payment attempt), so posting the same thing twice is impossible."""

    organization_ref = models.CharField(max_length=22)
    number = models.CharField(max_length=14)                  # LE-000001, per customer
    kind = models.CharField(max_length=16)                    # issued, credit_note, paid, ...
    invoice_ref = models.CharField(max_length=22, blank=True, default="")
    document_ref = models.CharField(max_length=128)
    currency = models.CharField(max_length=3)
    posted_at = models.DateTimeField()
    actor_ref = models.CharField(max_length=64)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "kind", "document_ref"],
                                    name="billing_ledger_once_per_document"),
            models.UniqueConstraint(fields=["tenant_id", "number"], name="billing_ledger_number"),
        ]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="billing_le_scope_idx"),
            models.Index(fields=["organization_ref", "posted_at"], name="billing_le_org_idx"),
            models.Index(fields=["invoice_ref"], name="billing_le_invoice_idx"),
        ]


class LedgerLine(CellScopedModel):
    """One side of a posting: an account, the patient it concerns (for what patients owe), and an
    amount in whole minor units on the debit OR the credit side."""

    entry = models.ForeignKey(LedgerEntry, on_delete=models.PROTECT, related_name="lines")
    account = models.CharField(max_length=24, choices=LedgerAccount.choices)
    person_ref = models.CharField(max_length=22, blank=True, default="")
    debit_minor = models.PositiveBigIntegerField(default=0)
    credit_minor = models.PositiveBigIntegerField(default=0)

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="billing_ll_scope_idx"),
            models.Index(fields=["account", "person_ref"], name="billing_ll_account_idx"),
        ]
