"""A doctor's referral of a patient to a service, and the receiving clinic's decision.

Services, organizations, doctors and patients belong to other modules: referenced by public id.
The docs keep every receiving decision as its own append-only row; here the row holds the LATEST
decision and the audit chain keeps the history (DEV-039).
"""
from __future__ import annotations

from django.db import models
from django.db.models import Q

from foundation.models import CellScopedModel


class ReferralState(models.TextChoices):
    ISSUED = "issued", "Sent"
    ACCEPTED = "accepted", "Accepted"
    NEEDS_INFO = "needs_info", "More information needed"
    DECLINED = "declined", "Declined"


OPEN_STATES = (ReferralState.ISSUED, ReferralState.NEEDS_INFO)


class Urgency(models.TextChoices):
    ROUTINE = "routine", "Routine"
    URGENT = "urgent", "Urgent"


class Referral(CellScopedModel):
    person_ref = models.CharField(max_length=22)          # the patient
    referrer_ref = models.CharField(max_length=22)        # the doctor (trust Actor.public_id)
    from_organization_ref = models.CharField(max_length=22)
    service_ref = models.CharField(max_length=22)         # where the patient is sent
    destination_organization_ref = models.CharField(max_length=22)   # copied from the service
    reason = models.CharField(max_length=500)
    urgency = models.CharField(max_length=16, choices=Urgency.choices, default=Urgency.ROUTINE)
    state = models.CharField(
        max_length=16, choices=ReferralState.choices, default=ReferralState.ISSUED)
    decided_by_ref = models.CharField(max_length=22, blank=True, default="")
    decision_reason = models.CharField(max_length=500, blank=True, default="")
    decided_at = models.DateTimeField(null=True, blank=True)
    # Receiving side (GHE-14 WF-16, WF-17). Receipt by staff is not acceptance of care: it only
    # says the referral was seen. The clinician who owns the inbox (or the fallback) decides.
    owner_ref = models.CharField(max_length=22, blank=True, default="")
    acknowledged_by_ref = models.CharField(max_length=22, blank=True, default="")
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    # Who holds clinical responsibility: the sender until a receiving clinician accepts (a decline
    # leaves it with the sender). "" on older rows, which means the sender.
    responsible_ref = models.CharField(max_length=22, blank=True, default="")
    # DEV-750: the waiting-list entry accepting it created at the receiving clinic ("" until then).
    waitlist_ref = models.CharField(max_length=22, blank=True, default="", db_default="")

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="referral_scope_idx"),
            models.Index(fields=["person_ref"], name="referral_person_idx"),
            models.Index(fields=["referrer_ref"], name="referral_referrer_idx"),
            models.Index(fields=["destination_organization_ref"], name="referral_dest_idx"),
        ]
        constraints = [
            # The database refuses a second open referral of the same patient to the same service.
            models.UniqueConstraint(
                fields=["tenant_id", "person_ref", "service_ref"],
                condition=Q(state__in=["issued", "needs_info"]),
                name="referral_one_open_per_person_service",
            ),
        ]


class ReferralInbox(CellScopedModel):
    """Who answers referrals sent to one clinic site: a named owner and a fallback (both doctors
    there). Without an owner nobody can accept (DEV-109)."""

    organization_ref = models.CharField(max_length=22)
    owner_ref = models.CharField(max_length=22)
    fallback_ref = models.CharField(max_length=22, blank=True, default="")
    set_by_ref = models.CharField(max_length=22)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="refinbox_scope_idx")]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "organization_ref"], name="referral_inbox_one_per_site"),
        ]
