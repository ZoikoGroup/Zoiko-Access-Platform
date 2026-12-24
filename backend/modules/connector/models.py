"""Partner connectors (GHE-13, GHE-22): operations Zoiko asks an outside system to perform.

Zoiko never decides that something happened in a partner's system. It records what it ASKED, what
the partner SAID, and how sure it is. The states keep those apart:

  pending    queued; nothing has been sent yet
  sent       a worker has the call in hand (if it crashes here the outcome is unknown)
  accepted   the partner acknowledged receipt: a TECHNICAL receipt, not an outcome
  confirmed  the partner (the source) says it is done
  rejected   the partner says no
  unknown    we cannot tell (timeout, lost answer): reconciliation asks the partner, nobody guesses
  dead       gave up; a person must look (redrive or resolve it by hand)
"""
from __future__ import annotations

from django.db import models
from django.db.models import Q

from foundation.models import CellScopedModel
from foundation.timeutil import utc_now


class OperationState(models.TextChoices):
    PENDING = "pending", "Queued"
    SENT = "sent", "Being sent"
    ACCEPTED = "accepted", "Received by the partner"
    CONFIRMED = "confirmed", "Confirmed by the partner"
    REJECTED = "rejected", "Refused by the partner"
    UNKNOWN = "unknown", "Outcome unknown"
    DEAD = "dead", "Needs a person"
    # T-35 (DEV-609): withdrawn on our side before it was ever sent (the patient withdrew, the
    # clinic cancelled). Only a `pending` one: anything that may have arrived is never "taken back".
    CANCELLED = "cancelled", "Cancelled before it was sent"
    WITHDRAWN = "withdrawn", "Withdrawn before it was sent"      # DEV-589


# States from which nothing more happens by itself.
FINAL_STATES = (OperationState.CONFIRMED, OperationState.REJECTED, OperationState.CANCELLED)
# States a worker still has to move along: waiting to be sent, or waiting for the partner's answer.
WORK_STATES = (OperationState.PENDING, OperationState.ACCEPTED, OperationState.UNKNOWN)


class ExternalOperation(CellScopedModel):
    connector_key = models.CharField(max_length=64)          # which adapter, e.g. "simulator"
    operation_type = models.CharField(max_length=64)         # e.g. "booking.confirm"
    subject_ref = models.CharField(max_length=64)            # what it is about (an id)
    organization_ref = models.CharField(max_length=22)       # the organization that asked
    idempotency_key = models.CharField(max_length=128)
    request = models.JSONField(default=dict)                 # flat references only (no PHI)
    request_digest = models.CharField(max_length=64)
    requested_by_ref = models.CharField(max_length=64)
    state = models.CharField(
        max_length=10, choices=OperationState.choices, default=OperationState.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=5)
    polls = models.PositiveSmallIntegerField(default=0)       # reconciliation questions asked
    max_polls = models.PositiveSmallIntegerField(default=8)
    next_attempt_at = models.DateTimeField(default=utc_now)
    sent_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    # Set when what was asked is no longer wanted (DEV-589): it is never sent (again).
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    partner_ref = models.CharField(max_length=128, blank=True, default="")
    last_error = models.CharField(max_length=64, blank=True, default="")   # exception CLASS only
    last_code = models.CharField(max_length=64, blank=True, default="")    # partner reason code
    # When a person switched the partner off (its version suspended) while this was still in
    # flight: it is held, and the clinic is given it as work to settle (T-55, DEV-607).
    held_at = models.DateTimeField(null=True, blank=True)
    # T-63 (DEV-608): when a PERSON settled it, how they checked (their own words, no patient
    # identifiers) and the state it was in before, so the uncertainty is never erased.
    resolution_note = models.CharField(max_length=200, blank=True, default="")
    settled_from = models.CharField(max_length=10, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="extop_scope_idx"),
            models.Index(fields=["state", "next_attempt_at"], name="extop_due_idx"),
            models.Index(fields=["subject_ref"], name="extop_subject_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "connector_key", "idempotency_key"],
                name="extop_idempotent_per_connector"),
            models.CheckConstraint(
                condition=~Q(state__in=["confirmed", "rejected"]) | Q(finished_at__isnull=False),
                name="extop_final_has_finish_time"),
        ]


class OperationEventType(models.TextChoices):
    REQUESTED = "requested", "Requested"
    SENT = "sent", "Sent to the partner"
    ACCEPTED = "accepted", "Receipt acknowledged"
    CONFIRMED = "confirmed", "Confirmed by the partner"
    REJECTED = "rejected", "Refused by the partner"
    UNKNOWN = "unknown", "Outcome unknown"
    RETRY = "retry", "Will try again"
    DEAD = "dead", "Gave up"
    REDRIVEN = "redriven", "Put back in the queue by a person"
    RESOLVED = "resolved", "Settled by a person"
    HELD = "held", "Held: the partner was switched off"           # T-55 (DEV-607)
    CANCELLED = "cancelled", "Cancelled before it was sent"        # T-35 (DEV-609)
    WITHDRAWN = "withdrawn", "No longer wanted"


class OperationEvent(CellScopedModel):
    """One step in an operation's life. Append-only (the database refuses UPDATE and DELETE) and
    chained: each row carries the digest of the one before it. References and codes only."""

    operation = models.ForeignKey(
        ExternalOperation, on_delete=models.PROTECT, related_name="events")
    seq = models.PositiveIntegerField()
    event_type = models.CharField(max_length=10, choices=OperationEventType.choices)
    state_after = models.CharField(max_length=10)
    actor_ref = models.CharField(max_length=64)               # a login's id, or "system"
    code = models.CharField(max_length=64, blank=True, default="")   # reason or error class
    occurred_at = models.DateTimeField()
    prev_digest = models.CharField(max_length=64)
    record_digest = models.CharField(max_length=64)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="opevent_scope_idx")]
        constraints = [
            models.UniqueConstraint(fields=["operation", "seq"], name="opevent_one_per_seq"),
        ]


class CircuitState(models.TextChoices):
    CLOSED = "closed", "Working"
    OPEN = "open", "Paused after failures"
    HALTED = "halted", "Stopped until a person resets it"


class ConnectorCircuit(CellScopedModel):
    """Whether this customer's calls to one connector are paused (DEV-221, see circuit.py)."""

    connector_key = models.CharField(max_length=64)
    state = models.CharField(max_length=8, choices=CircuitState.choices,
                             default=CircuitState.CLOSED)
    failures = models.PositiveIntegerField(default=0)            # failed calls in a row
    open_until = models.DateTimeField(null=True, blank=True)
    cooldown_seconds = models.PositiveIntegerField(default=0)
    last_code = models.CharField(max_length=64, blank=True, default="")   # error class or code

    class Meta(CellScopedModel.Meta):
        constraints = [models.UniqueConstraint(fields=["tenant_id", "connector_key"],
                                               name="connector_one_circuit")]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="circuit_scope_idx")]


class CertStage(models.TextChoices):
    SANDBOX = "sandbox", "Being tried with synthetic data"
    CERTIFIED = "certified", "Certified, not live"
    LIVE = "live", "Live"
    SUSPENDED = "suspended", "Suspended"


class ConnectorCertification(CellScopedModel):
    """How far one version of a partner's interface has been approved (GHE-13 T-47, T-48;
    DEV-230). Kept in Zoiko's platform space, like country packs. A new profile version is a new
    row, starting again in the sandbox."""

    connector_key = models.CharField(max_length=64)
    profile_version = models.CharField(max_length=32)
    stage = models.CharField(max_length=10, choices=CertStage.choices, default=CertStage.SANDBOX)
    enrolled_by_ref = models.CharField(max_length=22)
    certified_by_ref = models.CharField(max_length=22, blank=True, default="")
    live_by_ref = models.CharField(max_length=22, blank=True, default="")
    note = models.CharField(max_length=300, blank=True, default="")
    # T-44 (DEV-611): what the certification covers. Set in the sandbox, certified as a whole, and
    # never changed after: the countries (ISO 3166 alpha-2) and use cases it may be used for, and
    # the reference of the approved contract with the partner. Nothing goes live without all three.
    regions = models.JSONField(default=list, blank=True)
    use_cases = models.JSONField(default=list, blank=True)
    contract_ref = models.CharField(max_length=40, blank=True, default="")
    # GHE-18 C-08 (DEV-644): what the contract says about speed, part of the certified scope. An
    # answer slower than max_response_ms counts against the circuit like a failure, and the
    # circuit opens after failures_to_open bad calls in a row (the developer's 5 when not set).
    max_response_ms = models.PositiveIntegerField(null=True, blank=True)
    failures_to_open = models.PositiveSmallIntegerField(null=True, blank=True)
    # T-48 (DEV-612): how the partner authenticates, as its adapter declares it ("" when it does
    # not). A certification belongs to one version AND one way of authenticating: a change of
    # either is a new certification, so it is no longer live until recertified.
    auth_scheme = models.CharField(max_length=40, blank=True, default="")
    idempotent = models.BooleanField(null=True, blank=True)       # as declared when enrolled
    # The automated compatibility check run for this version: {ok, problems, risk, reasons,
    # against, checked_at}. Certifying needs one that passed.
    compatibility = models.JSONField(default=dict, blank=True)
    # A low-risk change carried over from this earlier LIVE version instead of a new sandbox run.
    carried_from_version = models.CharField(max_length=32, blank=True, default="")
    # T-47 (DEV-744): each approval step, signed: [{step, actor, at, key_id, signature}].
    approvals = models.JSONField(default=list, blank=True)

    class Meta(CellScopedModel.Meta):
        constraints = [models.UniqueConstraint(
            fields=["tenant_id", "connector_key", "profile_version", "auth_scheme"],
            name="connector_one_certification_per_version_auth")]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="cert_scope_idx")]


class ApplicationStatus(models.TextChoices):
    SUBMITTED = "submitted", "Waiting for Zoiko"
    ACCEPTED = "accepted", "Accepted: in certification"
    DECLINED = "declined", "Declined"


class CertificationApplication(CellScopedModel):
    """A partner's developer asks Zoiko to certify their system (DEV-373). Kept in Zoiko's
    platform space with the certifications. Accepting it enrols the system in the sandbox; from
    then on the developer follows the certification's own stages."""

    applicant_tenant_ref = models.CharField(max_length=22)
    applicant_name = models.CharField(max_length=200)
    applicant_actor_ref = models.CharField(max_length=22)
    connector_key = models.CharField(max_length=64)
    profile_version = models.CharField(max_length=32)
    note = models.CharField(max_length=300, blank=True, default="")
    status = models.CharField(max_length=10, choices=ApplicationStatus.choices,
                              default=ApplicationStatus.SUBMITTED)
    decided_by_ref = models.CharField(max_length=22, blank=True, default="")
    decision_note = models.CharField(max_length=300, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        constraints = [models.UniqueConstraint(
            fields=["tenant_id", "applicant_tenant_ref", "connector_key", "profile_version"],
            condition=models.Q(status="submitted"), name="connector_one_open_application")]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="connector_app_scope_idx")]

