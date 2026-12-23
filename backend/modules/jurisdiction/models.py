"""Country capability packs (docs GHE-04): the recorded rules for one country and service, how far
they have been reviewed, and who attested to them.

The specification's lifecycle goes DRAFT, VALIDATED, EXPERT_REVIEW, SIGNED, then STAGED_IN_CELL,
PREFLIGHT and CANARY, a local go-live gate, and ACTIVE. This build stops at SIGNED (plus suspended
and retired): nothing here can make a pack live, because cell staging, preflight and the local
go-live gate do not exist (DEV-128). A status here is never evidence of a licence.
"""
from __future__ import annotations

from django.db import models

from foundation.models import CellScopedModel


class PackStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    VALIDATED = "validated", "Checked"
    EXPERT_REVIEW = "expert_review", "With the reviewers"
    SIGNED = "signed", "Approved on record"
    SUSPENDED = "suspended", "Suspended"
    RETIRED = "retired", "Retired"


class CountryPack(CellScopedModel):
    pack_ref = models.CharField(max_length=64)               # e.g. "gb-care-navigation"
    country = models.CharField(max_length=2)                 # ISO 3166-1 alpha-2
    service = models.CharField(max_length=40)
    revision = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=16, choices=PackStatus.choices, default=PackStatus.DRAFT)
    manifest = models.JSONField(default=dict)
    content_hash = models.CharField(max_length=64)           # approvals bind this exact value
    author_ref = models.CharField(max_length=22)
    note = models.CharField(max_length=300, blank=True, default="")   # last reject/suspend reason
    # Set when the pack is signed; checked on every read (DEV-210). Empty means "not signed".
    signature = models.CharField(max_length=100, blank=True, default="")    # base64 Ed25519
    signing_key_id = models.CharField(max_length=16, blank=True, default="")
    # F-02 (DEV-802): exactly what was signed, so content changed afterwards can be put back.
    signed_copy = models.JSONField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "pack_ref", "revision"],
                                    name="jurisdiction_pack_revision_unique"),
            # AT-16: two revisions of one pack can never both be in force, even when two requests
            # race. The database refuses the second (DEV-177).
            models.UniqueConstraint(fields=["tenant_id", "pack_ref"],
                                    condition=models.Q(status="signed"),
                                    name="jurisdiction_one_signed_revision"),
        ]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="jurisdiction_scope_idx"),
            models.Index(fields=["country", "status"], name="jurisdiction_country_idx"),
        ]


class SignedPackCopy(CellScopedModel):
    """The approved content of one signed revision, kept as it was signed (GHE-18 F-02, DEV-726).

    The signature covers the content, so a copy carries everything needed to check it again later.
    If the live pack is changed after signing, platform staff can put this copy back, but only while
    its own signature still checks out. Nothing here is ever edited.
    """

    pack_ref = models.CharField(max_length=64)
    revision = models.PositiveIntegerField()
    country = models.CharField(max_length=2)
    service = models.CharField(max_length=40)
    manifest = models.JSONField(default=dict)
    signature = models.CharField(max_length=100)
    signing_key_id = models.CharField(max_length=16)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "pack_ref", "revision"],
                                    name="jurisdiction_one_copy_per_revision"),
        ]
        indexes = [models.Index(fields=["cell_id", "tenant_id"],
                                name="jurisdiction_copy_scope_idx")]


class PackOwner(CellScopedModel):
    """The platform person answerable for one country pack, whatever its revision (GHE-18 F-02,
    DEV-733). When a pack drifts from its signature, the incident names its owner; a pack with no
    owner is flagged, so drift never waits on someone guessing whose it is. One row per pack."""

    pack_ref = models.CharField(max_length=64)
    owner_ref = models.CharField(max_length=22)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "pack_ref"],
                                    name="jurisdiction_one_owner_per_pack"),
        ]
        indexes = [models.Index(fields=["cell_id", "tenant_id"],
                                name="jurisdiction_owner_scope_idx")]


class PackApproval(CellScopedModel):
    pack = models.ForeignKey(CountryPack, on_delete=models.PROTECT, related_name="+")
    role = models.CharField(max_length=16)                   # "legal" or "clinical"
    approver_ref = models.CharField(max_length=22)
    content_hash = models.CharField(max_length=64)           # the exact content that was approved

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["pack", "role"],
                                    name="jurisdiction_one_approval_per_role"),
        ]
        indexes = [models.Index(fields=["cell_id", "tenant_id"],
                                name="jurisdiction_appr_scope_idx")]


class CorridorState(models.TextChoices):
    REQUESTED = "requested", "Waiting for approvals"
    APPROVED = "approved", "Approved by both countries"
    REFUSED = "refused", "Refused"
    REVOKED = "revoked", "Ended"


class TransferCorridor(CellScopedModel):
    source_country = models.CharField(max_length=2)
    receiving_country = models.CharField(max_length=2)
    purpose = models.CharField(max_length=20)
    state = models.CharField(max_length=10, choices=CorridorState.choices,
                             default=CorridorState.REQUESTED)
    requested_by_ref = models.CharField(max_length=22)
    reason = models.CharField(max_length=300, blank=True, default="")   # why asked, or why ended
    source_approved_by_ref = models.CharField(max_length=22, blank=True, default="")
    source_approved_at = models.DateTimeField(null=True, blank=True)
    receiving_approved_by_ref = models.CharField(max_length=22, blank=True, default="")
    receiving_approved_at = models.DateTimeField(null=True, blank=True)
    ended_by_ref = models.CharField(max_length=22, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        constraints = [models.UniqueConstraint(
            fields=["tenant_id", "source_country", "receiving_country", "purpose"],
            condition=models.Q(state__in=["requested", "approved"]),
            name="jurisdiction_one_live_corridor")]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="corridor_scope_idx")]
