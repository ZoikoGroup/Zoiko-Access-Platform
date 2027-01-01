"""The staff work queue: one row for each thing a clinic still has to do.

It points at the booking, referral or conversation by public id and says nothing about the patient:
the kind of work is the only text. Items are opened and closed by the events of the other modules
(see subscribers.py), so the queue can never disagree with what really happened.
"""
from __future__ import annotations

from django.db import models
from django.db.models import Q

from foundation.models import CellScopedModel


class Kind(models.TextChoices):
    CONFIRM_BOOKING = "confirm_booking", "Confirm an appointment"
    DECIDE_REFERRAL = "decide_referral", "Decide on a referral"
    ANSWER_MESSAGE = "answer_message", "Answer a patient message"
    ANSWER_DATA_REQUEST = "answer_data_request", "Answer a data request"
    SETTLE_PARTNER_OPERATION = "settle_partner_op", "Settle a partner operation"   # DEV-226
    TELL_CANCELLED = "tell_cancelled", "Cancel it in the booking system"           # DEV-589
    CONTACT_PATIENT = "contact_patient", "Contact a patient another way"     # TC39, DEV-449
    # A reviewed result's follow-up nobody accepted in time (GHE-13 T-57, DEV-615)
    FOLLOW_UP_RESULT = "follow_up_result", "Find someone to follow up a reviewed result"
    # A handoff nobody accepted within the approved escalation protocol (GHE-18 E-10, DEV-741)
    ESCALATED_HANDOFF = "escalated_handoff", "A handoff nobody has accepted yet"
    # A doctor opened emergency access to a patient; the administrator must review it (DEV-797)
    REVIEW_EMERGENCY = "review_emergency", "Review an emergency access"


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
    # A "result" handoff (DEV-615): the reviewed partner request whose follow-up is handed on, and
    # when nobody accepted it in time and it went to the clinic administrator.
    result_ref = models.CharField(max_length=22, blank=True, default="")
    escalated_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="handoff_scope_idx"),
            models.Index(fields=["holder_ref", "state"], name="handoff_holder_idx"),
        ]


class DutyShift(CellScopedModel):
    """A doctor on duty for critical results, from when to when (GHE-08 AT22; DEV-593)."""

    organization_ref = models.CharField(max_length=22)
    actor_ref = models.CharField(max_length=22)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    set_by_ref = models.CharField(max_length=22)
    ended_at = models.DateTimeField(null=True, blank=True)       # ended early

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="duty_shift_scope_idx")]


class CriticalProtocol(CellScopedModel):
    """How critical results are to be handled, as agreed with one partner (GHE-08 AT20)."""

    organization_ref = models.CharField(max_length=22)
    partner_ref = models.CharField(max_length=22)
    partner_name = models.CharField(max_length=120)
    agreement = models.CharField(max_length=300)        # what was agreed, and where it is written
    review_on = models.DateField()                      # after this day it no longer counts
    set_by_ref = models.CharField(max_length=22)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="crit_protocol_scope_idx")]
