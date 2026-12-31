"""Tables owned by the foundation: the outbox, the inbox and idempotency keys.

Django finds a model only if it is imported here, so the abstract base is re-exported too
(tests and other modules import `foundation.models.CellScopedModel`).
"""
from __future__ import annotations

import uuid

from django.db import models
from django.db.models import BigIntegerField, Func, Q, Value

from .basemodels import CellScopedModel
from .timeutil import utc_now

__all__ = [
    "CellScopedModel", "EmailAttempt", "IdempotencyKey", "InboxMessage", "MailState", "OutboxEvent",
    "OutboxState", "QueuedEmail",
]

OUTBOX_SEQUENCE = "foundation_outbox_seq"


class OutboxState(models.TextChoices):
    PENDING = "pending", "Pending"
    PUBLISHED = "published", "Published"
    QUARANTINED = "quarantined", "Quarantined"  # gave up retrying; a person must look


class OutboxEvent(CellScopedModel):
    """An event recorded in the SAME transaction as the change that caused it.

    A relay later delivers it at least once. Payloads carry references and small flags only,
    never personal or clinical content.
    """

    # Strictly increasing number from a database sequence: the delivery order.
    seq = models.BigIntegerField(
        unique=True,
        editable=False,
        db_default=Func(
            Value(OUTBOX_SEQUENCE), function="nextval", output_field=BigIntegerField()
        ),
    )
    event_id = models.UUIDField(unique=True, default=uuid.uuid4, editable=False)  # random: shared
    event_type = models.CharField(max_length=100)  # e.g. booking.partner.confirmed.v1
    schema_version = models.PositiveSmallIntegerField(default=1)
    aggregate_type = models.CharField(max_length=64)
    aggregate_ref = models.CharField(max_length=64)  # public_id of the thing that changed
    ordering_key = models.CharField(max_length=128)  # events with the same key stay in order
    dedupe_key = models.CharField(max_length=128, blank=True, default="")  # "" = none
    payload = models.JSONField(default=dict)
    correlation_id = models.CharField(max_length=64)
    causation_id = models.CharField(max_length=64, blank=True, default="")
    occurred_at = models.DateTimeField()
    state = models.CharField(
        max_length=16, choices=OutboxState.choices, default=OutboxState.PENDING
    )
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=utc_now)
    published_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=64, blank=True, default="")  # exception CLASS only

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="outbox_scope_idx"),
            models.Index(fields=["state", "next_attempt_at"], name="outbox_due_idx"),
            models.Index(fields=["ordering_key", "seq"], name="outbox_order_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "dedupe_key"],
                condition=~Q(dedupe_key=""),
                name="outbox_dedupe_per_tenant",
            )
        ]


class InboxMessage(CellScopedModel):
    """Remembers which events a consumer already handled, so duplicates change nothing."""

    consumer = models.CharField(max_length=100)
    event_id = models.UUIDField()
    processed_at = models.DateTimeField(default=utc_now)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="inbox_scope_idx")]
        constraints = [
            models.UniqueConstraint(fields=["consumer", "event_id"], name="inbox_once_per_consumer")
        ]


class IdempotencyKey(CellScopedModel):
    """Remembers the answer to a request, so repeating the request repeats the answer."""

    scope = models.CharField(max_length=200)  # who + which operation
    key_hash = models.CharField(max_length=64)  # sha256 of the client key (key not kept)
    request_digest = models.CharField(max_length=64)  # sha256 of the request (not kept)
    result = models.JSONField(default=dict)  # small: references and flags only
    completed_at = models.DateTimeField(default=utc_now)
    expires_at = models.DateTimeField()

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="idem_scope_idx")]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "scope", "key_hash"], name="idempotency_once_per_scope"
            )
        ]


class MailState(models.TextChoices):
    QUEUED = "queued", "Queued"
    SENDING = "sending", "Sending"
    SENT = "sent", "Sent"
    FAILED = "failed", "Failed"  # gave up; a person must look
    CANCELLED = "cancelled", "Cancelled before it was sent"   # TC37, DEV-182
    # Its template version is not approved yet (DEV-386): kept, and sent once it is approved.
    HELD = "held", "Held: its template is not approved yet"


class QueuedEmail(CellScopedModel):
    """An email waiting to be sent by the worker, never inside a web request.

    Like the outbox, this table is NOT row-level secured: the worker sends for every tenant.
    It is private to foundation/mail.py. The body may hold a one-time link, so it is wiped as soon
    as the mail is sent, and the address is replaced by a masked form.
    """

    kind = models.CharField(max_length=32)               # verify_email, reset_password, ...
    to_address = models.CharField(max_length=254)
    subject = models.CharField(max_length=200)
    body = models.TextField(blank=True, default="")
    state = models.CharField(max_length=16, choices=MailState.choices, default=MailState.QUEUED)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=utc_now)
    locked_until = models.DateTimeField(null=True, blank=True)   # a claim that expires if we crash
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=64, blank=True, default="")  # exception CLASS only
    # SHA-256 of "subject, a line break, body" as queued. It stays after the body is wiped, so there
    # is evidence of exactly what was sent without keeping a one-time link (GHE-16, DEV-113).
    content_digest = models.CharField(max_length=64, blank=True, default="")
    # The approved template and version it was built from (DEV-386, GHE-16 template_version).
    template_key = models.CharField(max_length=40, blank=True, default="")
    template_version = models.CharField(max_length=16, blank=True, default="")
    batch_ref = models.CharField(max_length=22, blank=True, default="")  # TC24: recall
    # What the provider later said happened (DEV-354): delivered, bounced, dropped or deferred.
    # "Sent" only means the provider accepted it; this is the closest we get to "arrived".
    delivery_status = models.CharField(max_length=12, blank=True, default="")
    delivery_at = models.DateTimeField(null=True, blank=True)
    # The access a guardian's email rests on (a trust ProxyGrant public id, GHE-06 AT-17). Ending
    # or suspending that access withdraws the emails still waiting. Empty for every other email.
    grant_ref = models.CharField(max_length=22, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="mail_scope_idx"),
            models.Index(fields=["grant_ref"], name="mail_grant_idx",
                         condition=~models.Q(grant_ref="")),
            models.Index(fields=["state", "next_attempt_at"], name="mail_due_idx"),
        ]


class QueuedText(CellScopedModel):
    """A text message waiting for the worker (DEV-194). Built only from an approved template
    (foundation/texts.py), so it never holds care details. Like the mail queue it is not row-level
    secured; the body is wiped and the number masked once it is sent or given up."""

    kind = models.CharField(max_length=32)
    to_number = models.CharField(max_length=32)
    template = models.CharField(max_length=32)
    body = models.CharField(max_length=320, blank=True, default="")
    state = models.CharField(max_length=16, choices=MailState.choices, default=MailState.QUEUED)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=utc_now)
    locked_until = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=64, blank=True, default="")
    content_digest = models.CharField(max_length=64, blank=True, default="")
    batch_ref = models.CharField(max_length=22, blank=True, default="")  # TC24: recall
    template_version = models.CharField(max_length=16, blank=True, default="")   # DEV-386
    # DEV-199: the provider's id for the message, and how far it got by the provider's receipts.
    provider_ref = models.CharField(max_length=64, blank=True, default="")
    delivery_status = models.CharField(max_length=16, blank=True, default="")
    delivery_updated_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["state", "next_attempt_at"], name="text_due_idx"),
                   models.Index(fields=["provider_ref"], name="text_provider_idx")]


class QueuedPush(CellScopedModel):
    """A push notification waiting for the worker (A11). Like a text it is built only from an
    approved wording (foundation/push.py), so it never holds care details. The device's push
    address and keys are ENCRYPTED here, and wiped (with the body) once it is sent or given up.
    Plumbing like the mail queue: not row-level secured."""

    kind = models.CharField(max_length=32)
    subscription_ref = models.CharField(max_length=22)     # comms PushSubscription.public_id
    target_enc = models.TextField(blank=True, default="")  # endpoint and keys, encrypted
    title = models.CharField(max_length=60, blank=True, default="")
    body = models.CharField(max_length=320, blank=True, default="")
    urgency = models.CharField(max_length=8, default="normal")
    state = models.CharField(max_length=16, choices=MailState.choices, default=MailState.QUEUED)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=utc_now)
    locked_until = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=64, blank=True, default="")
    # The push service said the device is gone (404/410): its subscription is ended in the
    # customer's own space by the next run of comms.push (end_gone_subscriptions).
    batch_ref = models.CharField(max_length=22, blank=True, default="")  # TC24: recall
    gone = models.BooleanField(default=False)
    grant_ref = models.CharField(max_length=22, blank=True, default="")  # as QueuedEmail (AT-17)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["state", "next_attempt_at"], name="push_due_idx"),
                   models.Index(fields=["gone"], name="push_gone_idx"),
                   models.Index(fields=["grant_ref"], name="push_grant_idx",
                                condition=~models.Q(grant_ref=""))]


class EmailAttempt(models.Model):
    """One try at sending one email, written once and never changed (GHE-16 DeliveryAttempt:
    "immutable attempt history"). The queue row keeps only the latest state; this keeps every try,
    so a message that failed twice and then went through still shows both failures.

    "accepted" means the mail server took it. That is not delivery to a person and not that it was
    read. Like the queue it belongs to, this table is not tenant-scoped (the worker sends for every
    tenant) and holds no address, no text and no error message, only the error's class name.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email_ref = models.CharField(max_length=22)            # the QueuedEmail's public id
    attempt_no = models.PositiveSmallIntegerField()
    outcome = models.CharField(max_length=16)              # "accepted" or "failed"
    error = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(default=utc_now, editable=False)

    class Meta:
        indexes = [models.Index(fields=["created_at"], name="mailattempt_time_idx")]
        constraints = [
            models.UniqueConstraint(fields=["email_ref", "attempt_no"], name="mailattempt_once"),
        ]

    def __str__(self) -> str:
        return f"{self.email_ref} try {self.attempt_no}: {self.outcome}"


class ProviderCircuit(models.Model):
    """A circuit breaker for an outside provider (DEV-200, GHE-16 TC42). After several failures in a
    row it opens: nothing is sent to that provider for a while, and the work waits safely instead of
    using up its tries. The worker runs as a fresh job each minute, so the state lives here, not in
    memory. Not tenant-scoped: one provider serves every tenant."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=32, unique=True)
    failures = models.PositiveIntegerField(default=0)        # in a row
    open_until = models.DateTimeField(null=True, blank=True)
    opened_count = models.PositiveIntegerField(default=0)
    last_change = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utc_now, editable=False)

    def __str__(self) -> str:
        return f"{self.name}: {self.failures} failures"


class CircuitChange(models.Model):
    """One time a circuit breaker opened or closed (GHE-08 AT26, DEV-787): the history behind the
    live state, so on-call can see how often and how long a provider was down. Counts and times
    only, never an address or a message. Only ever added to. Not tenant-scoped."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=32)                      # texts, email, push
    kind = models.CharField(max_length=8)                       # opened or closed
    at = models.DateTimeField(default=utc_now)
    failures = models.PositiveIntegerField(default=0)           # in a row, when it opened
    seconds_open = models.PositiveIntegerField(null=True, blank=True)    # on a close

    class Meta:
        indexes = [models.Index(fields=["name", "-at"], name="circuit_change_name_at_idx")]

    def __str__(self) -> str:
        return f"{self.name} {self.kind} {self.at:%Y-%m-%d %H:%M}"


class TemplateApproval(CellScopedModel):
    """One version of one message template, and who approved it (DEV-386, GHE-16 WF-15).

    A version is approved only when BOTH a safety officer (clinical, R12) and a DIFFERENT person
    for privacy (Zoiko support, R11) have approved its exact wording. Like the mail queue this
    table is NOT row-level secured: every customer's sending reads it, and it holds no personal
    data, only wording and who approved it. Rows are made in Zoiko's platform tenant."""

    channel = models.CharField(max_length=8)                 # email | text
    key = models.CharField(max_length=40)
    version = models.CharField(max_length=16)
    wording = models.TextField()                             # exactly what was approved
    clinical_by_ref = models.CharField(max_length=22, blank=True, default="")
    clinical_at = models.DateTimeField(null=True, blank=True)
    privacy_by_ref = models.CharField(max_length=22, blank=True, default="")
    privacy_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)    # when the second one signed

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["cell_id", "channel", "key", "version"],
                                    name="template_approval_uq"),
        ]
        indexes = [models.Index(fields=["cell_id", "channel", "key"], name="template_appr_idx")]


class RateWindow(models.Model):
    """How many requests one caller made in one minute (DEV-387, GHE-13 "rate control"). The
    counter is shared by every server process, so it lives here. `key` is a keyed fingerprint
    (never a raw network address or login). Old windows are deleted by the worker. Not
    tenant-scoped and not row-level secured: plumbing, like the mail queue."""

    id = models.BigAutoField(primary_key=True)
    key = models.CharField(max_length=64)
    window_start = models.DateTimeField()
    count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["key", "window_start"], name="ratewindow_key_uq"),
        ]
        indexes = [models.Index(fields=["window_start"], name="ratewindow_start_idx")]

    def __str__(self) -> str:
        return f"{self.key[:12]}@{self.window_start:%H:%M}"


class JourneyRun(models.Model):
    """One run of the synthetic journey (DEV-686, GHE-18 E-04): did a pretend person get through
    readiness, the public lists and sign-in. Counts only: the step that failed, never a response,
    person or address. Kept 35 days, then deleted by the worker.

    `journey` is empty for the whole walk (DEV-686's indicator counts only those rows) and names one
    agreed journey (find_care, sign_in) for the per-journey rows the 99% release hold reads
    (DEV-823, DEV-825: foundation/journeys.py)."""

    id = models.BigAutoField(primary_key=True)
    at = models.DateTimeField(db_index=True)
    journey = models.CharField(max_length=32, blank=True, default="")
    ok = models.BooleanField()
    failed_step = models.CharField(max_length=32, blank=True, default="")

    def __str__(self) -> str:
        outcome = "ok" if self.ok else self.failed_step
        return f"{self.at:%Y-%m-%d %H:%M} {self.journey or 'whole'} {outcome}"


class SloMinute(models.Model):
    """Requests in one minute, cell-wide, for the 30-day error budget (DEV-388, GHE-18 section 05).
    Counts only: no route, tenant, person or address. Written by every web process (one upsert per
    request), so the budget survives restarts; kept 35 days, then deleted by the worker."""

    id = models.BigAutoField(primary_key=True)
    minute = models.DateTimeField(unique=True)
    total = models.PositiveIntegerField(default=0)
    server_errors = models.PositiveIntegerField(default=0)   # 5xx: the availability indicator
    # E-02 (DEV-464): answered, but the view found the answer wrong (foundation/sli.py). Counted
    # as failures alongside server_errors.
    invalid_results = models.PositiveIntegerField(default=0)
    fast = models.PositiveIntegerField(default=0)            # within the latency threshold

    def __str__(self) -> str:
        return f"{self.minute:%Y-%m-%d %H:%M} {self.server_errors}/{self.total}"
