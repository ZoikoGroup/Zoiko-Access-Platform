"""Links between an employer's enrolled person and a patient at a clinic (DEV-312, LEAD DECISION).

The employer enrols people by an opaque reference of its own (DEV-159). To count visits for them
without ever learning who they are, the employer gives each member a ONE-TIME CODE. The patient
types it into the patient app and agrees. Only then does that patient's activity count, and the
employer sees only monthly totals, never a person, a service or a clinic, and only when at least
the minimum group of different people contributed (10 by default).

This table lives in Zoiko's platform space. The employer never sees the clinic or the patient on a
row; the clinic's patient link is for the platform's own counting. The code itself is never stored,
only a keyed fingerprint of it.
"""

from __future__ import annotations

from django.db import models

from foundation.models import CellScopedModel


class LinkState(models.TextChoices):
    ISSUED = "issued", "Code issued, not used yet"
    REDEEMED = "redeemed", "Linked by the patient"
    REVOKED = "revoked", "Revoked"


CODE_DAYS = 30  # a code can be used for this long


class ProgrammeLink(CellScopedModel):
    employer_tenant_ref = models.CharField(max_length=22)
    employer_name = models.CharField(max_length=120)
    member_ref = models.CharField(max_length=40)  # the employer's own reference
    code_key = models.CharField(max_length=64)  # keyed fingerprint of the code
    state = models.CharField(max_length=10, choices=LinkState.choices, default=LinkState.ISSUED)
    expires_at = models.DateTimeField()
    created_by_ref = models.CharField(max_length=22)
    clinic_tenant_ref = models.CharField(max_length=22, blank=True, default="")
    person_ref = models.CharField(max_length=22, blank=True, default="")  # platform use only
    redeemed_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["employer_tenant_ref", "member_ref"],
                condition=models.Q(state__in=["issued", "redeemed"]),
                name="programme_one_live_link",
            ),
            models.UniqueConstraint(
                fields=["code_key"],
                condition=models.Q(state="issued"),
                name="programme_code_unique_while_issued",
            ),
        ]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="programme_scope_idx"),
            models.Index(fields=["employer_tenant_ref", "state"], name="programme_emp_idx"),
        ]


class ProgrammeBenefits(CellScopedModel):
    """GHE-15 benefits navigation (DEV-663): which kinds of service (catalogue categories) an
    employer's programme supports, and a short note, so a linked employee can find them. One row per
    employer, in the platform space next to the links. Nothing about any person: the employer
    writes it for everyone in the programme. It says what is supported, never that a service is
    available: the clinic confirms that."""

    employer_tenant_ref = models.CharField(max_length=22)
    employer_name = models.CharField(max_length=120)
    categories = models.JSONField(default=list)
    note = models.CharField(max_length=200, blank=True, default="")
    updated_by_ref = models.CharField(max_length=22)
    # DEV-664: the occupational-health provider (a clinic customer) employees may be handed to
    occupational_health_ref = models.CharField(max_length=22, blank=True, default="")
    occupational_health_name = models.CharField(max_length=120, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        constraints = [models.UniqueConstraint(
            fields=["tenant_id", "employer_tenant_ref"],
            name="programme_benefits_one_per_employer")]
        indexes = [models.Index(fields=["cell_id", "tenant_id"],
                                name="programme_benefits_scope_idx")]


class HandoffState(models.TextChoices):
    REQUESTED = "requested", "Asked for by the employee"
    ACCEPTED = "accepted", "Accepted by the provider, with a named owner"
    DECLINED = "declined", "Declined by the provider"
    WITHDRAWN = "withdrawn", "Withdrawn by the employee"


OPEN_HANDOFF = (HandoffState.REQUESTED, HandoffState.ACCEPTED)


class OccupationalHandoff(CellScopedModel):
    """GHE-15 occupational-health handoff (DEV-664, LEAD DECISION: the employee starts it). A linked
    employee asks to be handed to the occupational-health provider their employer's programme
    names. The provider learns only the name, birth date and confirmed email the employee agreed to
    share, sealed, and only while the handoff is open; withdrawing erases it. A person at the
    provider who accepts becomes its named owner. The employer never sees any of it."""

    link = models.ForeignKey(ProgrammeLink, on_delete=models.PROTECT, related_name="handoffs")
    provider_tenant_ref = models.CharField(max_length=22)
    provider_name = models.CharField(max_length=120)
    clinic_tenant_ref = models.CharField(max_length=22)
    person_ref = models.CharField(max_length=22)                       # platform use only
    requested_by_ref = models.CharField(max_length=22)
    state = models.CharField(max_length=10, choices=HandoffState.choices,
                             default=HandoffState.REQUESTED)
    shared_contact_enc = models.TextField(blank=True, default="")
    owner_ref = models.CharField(max_length=22, blank=True, default="")
    decided_by_ref = models.CharField(max_length=22, blank=True, default="")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=200, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        constraints = [models.UniqueConstraint(
            fields=["link"], condition=models.Q(state__in=["requested", "accepted"]),
            name="programme_one_open_handoff")]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="programme_handoff_scope_idx"),
            models.Index(fields=["provider_tenant_ref", "state"],
                         name="programme_handoff_prov_idx"),
        ]
