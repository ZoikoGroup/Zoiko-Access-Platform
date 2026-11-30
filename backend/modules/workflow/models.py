"""The staff work queue: one row for each thing a clinic still has to do.

It points at the booking, referral or conversation by public id and says nothing about the patient:
the kind of work is the only text. Items are opened and closed by the events of the other modules
(see subscribers.py), so the queue can never disagree with what really happened.
"""
from __future__ import annotations

from django.db import models
from django.db.models import Q

from foundation.ids import new_internal_id, new_public_id
from foundation.models import CellScopedModel
from foundation.timeutil import utc_now


class Kind(models.TextChoices):
    CONFIRM_BOOKING = "confirm_booking", "Confirm an appointment"
    DECIDE_REFERRAL = "decide_referral", "Decide on a referral"
    ANSWER_MESSAGE = "answer_message", "Answer a patient message"
    ANSWER_DATA_REQUEST = "answer_data_request", "Answer a data request"
    SETTLE_PARTNER_OPERATION = "settle_partner_op", "Settle a partner operation"   # DEV-226


class Status(models.TextChoices):
    OPEN = "open", "Open"
    DONE = "done", "Done"
    CANCELLED = "cancelled", "Cancelled"


class WorkItem(CellScopedModel):
    organization_ref = models.CharField(max_length=22)      # the clinic that has to act
    kind = models.CharField(max_length=24, choices=Kind.choices)
    subject_ref = models.CharField(max_length=22)           # the booking, referral or thread
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    due_at = models.DateTimeField()
    assigned_to_ref = models.CharField(max_length=22, blank=True, default="")   # a staff login
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="workitem_scope_idx"),
            models.Index(
                fields=["organization_ref", "status", "due_at"], name="workitem_queue_idx"),
        ]
        constraints = [
            # One open item for each piece of work.
            models.UniqueConstraint(
                fields=["tenant_id", "kind", "subject_ref"], condition=Q(status="open"),
                name="workitem_one_open_per_subject"),
        ]


class ItemEventType(models.TextChoices):
    OPENED = "opened", "Opened"
    CLAIMED = "claimed", "Taken by a person"
    RELEASED = "released", "Given back"
    DONE = "done", "Done"
    CANCELLED = "cancelled", "No longer needed"


class WorkItemEvent(CellScopedModel):
    """One step in the life of a work item (the design's workflow transition). Append-only: the
    database refuses UPDATE and DELETE. Each row carries the digest of the one before it. It holds
    only references: nothing about a patient."""

    item = models.ForeignKey(WorkItem, on_delete=models.PROTECT, related_name="events")
    seq = models.PositiveIntegerField()                 # 1, 2, 3... for this item, no gaps
    event_type = models.CharField(max_length=12, choices=ItemEventType.choices)
    status_after = models.CharField(max_length=16)
    # A login's public id, "patient" (the patient side acted) or "system" (it closed itself).
    actor_ref = models.CharField(max_length=64)
    occurred_at = models.DateTimeField()
    prev_digest = models.CharField(max_length=64)
    record_digest = models.CharField(max_length=64)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="itemevent_scope_idx")]
        constraints = [
            models.UniqueConstraint(fields=["item", "seq"], name="itemevent_one_per_seq"),
        ]


# --------------------------------------------------------------------------- the workflow engine
# (GHE-12). The work queue above is a task list; these tables hold the durable journeys: versioned
# definitions, running instances pinned to one version, an append-only chain of transitions, timers
# and the exceptions a timer raises.


class DefinitionState(models.TextChoices):
    RELEASED = "released", "Released"
    RETIRED = "retired", "Retired (no new instances)"


class WorkflowDefinition(models.Model):
    """One released version of a journey. Holds no patient data, so it is cell-wide (not
    tenant-scoped, like `trust.Tenant`). The body never changes after release: the database
    refuses it."""

    id = models.UUIDField(primary_key=True, default=new_internal_id, editable=False)
    public_id = models.CharField(max_length=22, unique=True, default=new_public_id, editable=False)
    cell_id = models.CharField(max_length=32, editable=False)
    key = models.CharField(max_length=64)               # e.g. "J1.booking"
    version = models.PositiveIntegerField()
    body = models.JSONField()
    body_digest = models.CharField(max_length=64)
    state = models.CharField(
        max_length=10, choices=DefinitionState.choices, default=DefinitionState.RELEASED)
    released_at = models.DateTimeField(default=utc_now, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["cell_id", "key", "version"], name="wfdef_key_version_unique"),
        ]

    def __str__(self) -> str:
        return f"{self.key} v{self.version}"


class PathwayStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published (cannot change)"
    RETIRED = "retired", "Retired (no new instances)"


class Overlay(models.TextChoices):
    """Operational health of a pathway, a separate dimension that never replaces the state."""

    CLEAR = "clear", "Clear"
    AT_RISK = "at_risk", "At risk"
    EXCEPTION = "exception", "Exception"
    RECONCILING = "reconciling", "Reconciling with the source"


class PathwayDefinition(CellScopedModel):
    """A pathway a clinic administrator wrote: the universal states in order, its timers and the
    country-pack capabilities it needs (pathways.py). Published versions never change."""

    key = models.CharField(max_length=64)
    version = models.PositiveIntegerField(default=1)
    journey = models.CharField(max_length=64)
    path = models.JSONField(default=list)                     # the states it goes through
    timer_policies = models.JSONField(default=list)           # [{state, kind, after_minutes}]
    required_capabilities = models.JSONField(default=list)
    status = models.CharField(max_length=10, choices=PathwayStatus.choices,
                              default=PathwayStatus.DRAFT)
    content_hash = models.CharField(max_length=64)
    created_by_ref = models.CharField(max_length=22)
    published_by_ref = models.CharField(max_length=22, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "key", "version"],
                                    name="wfpath_key_version_unique"),
        ]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="wfpath_scope_idx")]


class InstanceStatus(models.TextChoices):
    RUNNING = "running", "Running"
    COMPLETED = "completed", "Completed"
    CANCELLED = "cancelled", "Cancelled"


class WorkflowInstance(CellScopedModel):
    """One journey (`definition`, a released journey) or one pathway (`pathway`, written by a clinic
    administrator). Exactly one of the two is set."""

    definition = models.ForeignKey(
        WorkflowDefinition, on_delete=models.PROTECT, related_name="instances",
        null=True, blank=True)
    pathway = models.ForeignKey(
        PathwayDefinition, on_delete=models.PROTECT, related_name="instances",
        null=True, blank=True)
    pathway_key = models.CharField(max_length=64, blank=True, default="")
    overlay = models.CharField(max_length=12, choices=Overlay.choices, default=Overlay.CLEAR)
    blocked_from = models.CharField(max_length=40, blank=True, default="")
    blocked_owner_ref = models.CharField(max_length=22, blank=True, default="")
    closure_digest = models.CharField(max_length=64, blank=True, default="")
    # The key a pathway was started with and a fingerprint of what was asked, so asking again is
    # safe and asking something different under the same key is a conflict (DEV-145).
    start_key = models.CharField(max_length=64, blank=True, default="")
    start_digest = models.CharField(max_length=64, blank=True, default="")
    subject_ref = models.CharField(max_length=64)        # what the journey is about (an id)
    organization_ref = models.CharField(max_length=22, blank=True, default="")
    state = models.CharField(max_length=40)
    status = models.CharField(
        max_length=10, choices=InstanceStatus.choices, default=InstanceStatus.RUNNING)
    owner_ref = models.CharField(max_length=64)          # the accountable party for this journey
    zone = models.CharField(max_length=64, default="UTC")   # the IANA zone deadlines are read in
    # Timer lengths this journey uses instead of the definition's ({"acknowledge_by": 1440}, in
    # minutes), and the clinic's opening hours when deadlines count only open time. Both are copied
    # here when the journey starts, so changing the clinic's settings later never moves a deadline.
    timer_minutes = models.JSONField(default=dict, blank=True)
    business_hours = models.JSONField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="wfinst_scope_idx"),
            models.Index(fields=["subject_ref"], name="wfinst_subject_idx"),
        ]
        constraints = [
            # One running journey of a kind for each subject.
            models.UniqueConstraint(
                fields=["tenant_id", "definition", "subject_ref"],
                condition=Q(status="running"), name="wfinst_one_running_per_subject"),
            # One live pathway of a kind (any version) for each subject.
            models.UniqueConstraint(
                fields=["tenant_id", "pathway_key", "subject_ref"],
                condition=Q(status="running") & ~Q(pathway_key=""),
                name="wfinst_one_live_pathway"),
            models.UniqueConstraint(
                fields=["tenant_id", "start_key"], condition=~Q(start_key=""),
                name="wfinst_start_key_unique"),
            models.CheckConstraint(
                condition=Q(definition__isnull=False, pathway__isnull=True)
                | Q(definition__isnull=True, pathway__isnull=False),
                name="wfinst_journey_or_pathway"),
        ]


class WorkflowTransition(CellScopedModel):
    """One step of a journey. Append-only (the database refuses UPDATE and DELETE) and chained:
    each row carries the digest of the one before it. References only, nothing about a patient."""

    instance = models.ForeignKey(
        WorkflowInstance, on_delete=models.PROTECT, related_name="transitions")
    seq = models.PositiveIntegerField()
    transition = models.CharField(max_length=40)         # "start" for the first row
    from_state = models.CharField(max_length=40, blank=True, default="")
    to_state = models.CharField(max_length=40)
    actor_ref = models.CharField(max_length=64)
    actor_kind = models.CharField(max_length=10)
    evidence = models.JSONField(default=list)            # [{"kind": ..., "ref": ...}]
    # A pathway's step also keeps its health after the step, who acted in which role and for what
    # purpose, a note, the request's key, the definition version, and the access decision.
    overlay_after = models.CharField(max_length=12, blank=True, default="")
    role_code = models.CharField(max_length=8, blank=True, default="")
    purpose = models.CharField(max_length=32, blank=True, default="")
    note = models.CharField(max_length=300, blank=True, default="")
    idempotency_key = models.CharField(max_length=64, blank=True, default="")
    definition_version = models.PositiveIntegerField(default=0)
    policy_digest = models.CharField(max_length=64, blank=True, default="")
    decision_ref = models.CharField(max_length=40, blank=True, default="")
    occurred_at = models.DateTimeField()
    prev_digest = models.CharField(max_length=64)
    record_digest = models.CharField(max_length=64)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="wftrans_scope_idx")]
        constraints = [
            models.UniqueConstraint(fields=["instance", "seq"], name="wftrans_one_per_seq"),
            models.UniqueConstraint(
                fields=["instance", "idempotency_key"], condition=~Q(idempotency_key=""),
                name="wftrans_idempotent"),
        ]


class TimerStatus(models.TextChoices):
    PENDING = "pending", "Waiting"
    FIRED = "fired", "Fired"
    CANCELLED = "cancelled", "Cancelled"


class WorkflowTimer(CellScopedModel):
    """A deadline. When it passes it raises an exception for a person to look at: a timer is a
    prompt to escalate, never proof that anything happened (and a timer that fires after the
    journey ended does nothing)."""

    instance = models.ForeignKey(
        WorkflowInstance, on_delete=models.PROTECT, related_name="timers")
    name = models.CharField(max_length=40)
    state_name = models.CharField(max_length=40)         # the state that started it
    deadline_at = models.DateTimeField()                 # UTC
    zone = models.CharField(max_length=64)               # the zone the deadline was set in
    status = models.CharField(
        max_length=10, choices=TimerStatus.choices, default=TimerStatus.PENDING)
    fired_at = models.DateTimeField(null=True, blank=True)
    kind = models.CharField(max_length=32, blank=True, default="")      # a pathway timer's kind
    owner_ref = models.CharField(max_length=22, blank=True, default="")  # who answers it

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="wftimer_scope_idx"),
            models.Index(fields=["status", "deadline_at"], name="wftimer_due_idx"),
        ]


class ExceptionStatus(models.TextChoices):
    OPEN = "open", "Open"
    RESOLVED = "resolved", "Resolved"


class WorkflowException(CellScopedModel):
    instance = models.ForeignKey(
        WorkflowInstance, on_delete=models.PROTECT, related_name="exceptions")
    kind = models.CharField(max_length=24)               # "timer_expired", "escalation"
    detail = models.CharField(max_length=64, blank=True, default="")    # the timer's name
    status = models.CharField(
        max_length=10, choices=ExceptionStatus.choices, default=ExceptionStatus.OPEN)
    raised_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by_ref = models.CharField(max_length=64, blank=True, default="")
    # An escalation (a pathway's timer ran out) is for a named person; tries that did not reach
    # anyone are counted. Only a person recording that someone was reached resolves it (WF-08).
    owner_ref = models.CharField(max_length=22, blank=True, default="")
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="wfexc_scope_idx")]


class HandoffState(models.TextChoices):
    OFFERED = "offered", "Offered, waiting for an answer"
    ACCEPTED = "accepted", "Accepted"
    DECLINED = "declined", "Declined"
    TIMED_OUT = "timed_out", "Nobody answered in time"
    CANCELLED = "cancelled", "Withdrawn by the sender"


class Handoff(CellScopedModel):
    """A patient's care offered to a named person (DEV-380); a discharge also names when care
    starts and a safeguarding contact (DEV-383). `holder_ref` is who has it now."""

    person_ref = models.CharField(max_length=22)
    organization_ref = models.CharField(max_length=22)
    kind = models.CharField(max_length=12)
    from_ref = models.CharField(max_length=22)
    to_ref = models.CharField(max_length=22)
    fallback_ref = models.CharField(max_length=22, blank=True, default="")
    holder_ref = models.CharField(max_length=22)
    tried_fallback = models.BooleanField(default=False)
    state = models.CharField(max_length=12, choices=HandoffState.choices,
                             default=HandoffState.OFFERED)
    note = models.CharField(max_length=300)
    decline_reason = models.CharField(max_length=200, blank=True, default="")
    offered_at = models.DateTimeField()
    due_at = models.DateTimeField()
    decided_at = models.DateTimeField(null=True, blank=True)
    start_date = models.DateField(null=True, blank=True)
    safeguarding_contact = models.CharField(max_length=120, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="handoff_scope_idx"),
            models.Index(fields=["holder_ref", "state"], name="handoff_holder_idx"),
        ]

