"""Audit events: an append-only, tamper-evident record of who did what.

Each row stores the hash of the previous row for the same tenant, so editing or removing an
old row breaks every hash after it. The database also refuses UPDATE and DELETE (see the
migration), so the chain is protected twice.
"""
from __future__ import annotations

from typing import Any

from django.db import models

from foundation.models import CellScopedModel

GENESIS_HASH = "0" * 64  # "previous hash" of the first event in a tenant's chain


class AuditOutcome(models.TextChoices):
    ALLOWED = "allowed", "Allowed"
    DENIED = "denied", "Denied"
    FAILED = "failed", "Failed"


class AuditEvent(CellScopedModel):
    chain_seq = models.PositiveBigIntegerField()  # 1, 2, 3... per tenant, no gaps
    occurred_at = models.DateTimeField()
    actor_ref = models.CharField(max_length=64)  # public_id of the actor, or "system"
    action = models.CharField(max_length=100)  # e.g. booking.confirm
    object_type = models.CharField(max_length=64)
    object_ref = models.CharField(max_length=64)  # public_id of the object touched
    outcome = models.CharField(max_length=16, choices=AuditOutcome.choices)
    reason_code = models.CharField(max_length=64, blank=True, default="")
    request_id = models.CharField(max_length=64)
    # Who and why, as the specification's audit_event lists (GHE-10). All blank on rows written
    # before these existed (hash_version 1) and for events with no signed-in person (a system job).
    actor_kind = models.CharField(max_length=16, blank=True, default="")    # patient, clinician...
    purpose_code = models.CharField(max_length=32, blank=True, default="")  # DIRECT_CARE...
    session_ref = models.CharField(max_length=32, blank=True, default="")  # a fingerprint
    source_service = models.CharField(max_length=32, blank=True, default="")
    build_digest = models.CharField(max_length=64, blank=True, default="")
    policy_digest = models.CharField(max_length=64, blank=True, default="")  # the rules in force
    # DEV-506 (T-49, hash_version 3): where the call came from (the API door and a keyed network
    # fingerprint, or "system") and the evidence the decision rested on (a reference, never data).
    origin = models.CharField(max_length=32, blank=True, default="")
    source_ref = models.CharField(max_length=64, blank=True, default="")
    # 1 = the layout this log started with; 2 = also covers the six fields above.
    hash_version = models.PositiveSmallIntegerField(default=1)
    details = models.JSONField(default=dict)  # flat, reference-only (foundation.payloads)
    prev_hash = models.CharField(max_length=64)
    event_hash = models.CharField(max_length=64)

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="audit_scope_idx"),
            models.Index(fields=["object_type", "object_ref"], name="audit_object_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "chain_seq"], name="audit_chain_unique"),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise PermissionError("audit events are append-only")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise PermissionError("audit events are append-only")


class AuditCheckpoint(CellScopedModel):
    """How far one customer's audit chain has been proven (decided 30 Nov 2026, DEV-414).

    `verified_seq`/`verified_hash`: the newest event proven to fit the chain. A screen then checks
    only events after it, plus that this event is unchanged. The worker re-checks the WHOLE chain
    once a day (`full_checked_at`, `full_ok`, `full_bad_seq`), so a change to an older event is
    still found, within a day; until fixed, a failed full check is reported on every screen."""

    verified_seq = models.PositiveBigIntegerField(default=0)
    verified_hash = models.CharField(max_length=64, blank=True, default="")
    full_checked_at = models.DateTimeField(null=True, blank=True)
    full_ok = models.BooleanField(default=True)
    full_bad_seq = models.PositiveBigIntegerField(null=True, blank=True)
    # TC64 (DEV-623): our signature over the proven point, "key id:hex".
    signature = models.CharField(max_length=100, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        constraints = [models.UniqueConstraint(fields=["tenant_id"],
                                               name="evidence_one_checkpoint_per_tenant")]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="evidence_ckpt_scope_idx")]


class DisclosureKind(models.TextChoices):
    REFERRAL = "referral", "A referral"
    REQUEST = "request", "A request to a partner"
    CLAIM = "claim", "A claim to a payer"


class DisclosureStage(models.TextChoices):
    SENT = "sent", "Sent"
    RELEASED = "released", "Details released with the patient’s agreement"
    WITHDRAWN = "withdrawn", "Agreement taken back"


class Disclosure(CellScopedModel):
    """One line of the disclosure log (DEV-352): information about a patient went to another
    organization. Append-only. Who, to whom and which record: never what was said."""

    person_ref = models.CharField(max_length=22)
    kind = models.CharField(max_length=12, choices=DisclosureKind.choices)
    stage = models.CharField(max_length=12, choices=DisclosureStage.choices)
    record_ref = models.CharField(max_length=22)          # the referral, request or claim
    organization_ref = models.CharField(max_length=22, blank=True, default="")   # the sender
    recipient_ref = models.CharField(max_length=22, blank=True, default="")
    recipient_name = models.CharField(max_length=200, blank=True, default="")
    actor_ref = models.CharField(max_length=64)           # who did it

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="disclosure_scope_idx"),
            models.Index(fields=["person_ref", "created_at"], name="disclosure_person_idx"),
            models.Index(fields=["record_ref", "created_at"], name="disclosure_record_idx"),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise PermissionError("the disclosure log is append-only")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise PermissionError("the disclosure log is append-only")


class IntegrityException(CellScopedModel):
    """A stored piece of evidence that no longer matches what was recorded about it (GHE-15 D-06,
    DEV-745). Found after a restore: the file's hash differs from the hash kept when it was
    stored, or it can no longer be read. Opening it is refused until a person has looked. Holds
    only what kind of record, which one and why: never the content."""

    kind = models.CharField(max_length=24)           # e.g. note_attachment, claim_attachment
    object_ref = models.CharField(max_length=22)
    reason = models.CharField(max_length=20)         # hash_differs | unreadable

    class Meta(CellScopedModel.Meta):
        constraints = [models.UniqueConstraint(
            fields=["tenant_id", "kind", "object_ref"], name="evidence_one_exception_per_record")]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="integrity_exc_scope_idx")]
