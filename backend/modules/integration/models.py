"""Outbound webhooks (docs GHE-13, sections 07-08, WF-09, WF-10).

A clinic administrator registers a web address and the kinds of event it wants. Zoiko then sends a
signed, reference-only message each time one happens. Delivery is at least once and never claims
exactly once; failed deliveries are retried with growing, jittered delays and finally parked in a
dead-letter list a person can redrive (DEV-127). The specification gives the controls but no
numbers, so every limit below is a proposal.
"""
from __future__ import annotations

import uuid

from django.db import models

from foundation.models import CellScopedModel


class EndpointState(models.TextChoices):
    PENDING = "pending_verification", "Waiting for the address to be verified"
    ACTIVE = "active", "Active"
    PAUSED = "paused", "Paused"
    REVOKED = "revoked", "Revoked"


class DeliveryState(models.TextChoices):
    PENDING = "pending", "Waiting to be sent"
    RETRYING = "retrying", "Will be tried again"
    DELIVERED = "delivered", "Receipt acknowledged"
    DEAD_LETTER = "dead_letter", "Gave up; needs a person"


class WebhookEndpoint(CellScopedModel):
    label = models.CharField(max_length=80)
    url = models.CharField(max_length=500)
    topics = models.JSONField(default=list)                   # event-type prefixes, e.g. "booking."
    key_id = models.CharField(max_length=20)                  # public; names the signing secret
    secret_enc = models.TextField()                           # sealed signing secret
    state = models.CharField(max_length=24, choices=EndpointState.choices,
                             default=EndpointState.PENDING)
    created_by_ref = models.CharField(max_length=22)
    verified_at = models.DateTimeField(null=True, blank=True)
    failure_streak = models.PositiveSmallIntegerField(default=0)   # dead letters in a row
    # Who receives what is sent here (API trace T-61, DEV-592): the customer's own system, an
    # employer or a payer. An employer or payer is sent only events that never concern a person.
    receiver_kind = models.CharField(max_length=16, default="clinic_system")
    # DEV-827 (WF-T27): a "partner" address belongs to ONE partner key (PartnerClient.public_id)
    # and is sent only news of workflows that key acted on. Empty for every other kind.
    partner_client_ref = models.CharField(max_length=22, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="webhook_ep_scope_idx"),
            models.Index(fields=["state"], name="webhook_ep_state_idx"),
        ]


class WebhookDelivery(CellScopedModel):
    endpoint = models.ForeignKey(WebhookEndpoint, on_delete=models.PROTECT, related_name="+")
    event_id = models.UUIDField()
    event_type = models.CharField(max_length=100)
    delivery_id = models.UUIDField(default=uuid.uuid4, editable=False)
    body = models.TextField()                                 # the exact bytes that are signed
    state = models.CharField(max_length=16, choices=DeliveryState.choices,
                             default=DeliveryState.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField()
    last_status = models.PositiveSmallIntegerField(null=True, blank=True)
    last_error = models.CharField(max_length=64, blank=True, default="")   # class name only
    delivered_at = models.DateTimeField(null=True, blank=True)
    # What a delivery that gives up still carries (GHE-13 T-23, DEV-146): who answers for it (the
    # person who registered the address), the access rules in force when it was queued, and a
    # fingerprint of the exact message, so nothing has to be reconstructed later.
    owner_ref = models.CharField(max_length=22, blank=True, default="")
    policy_digest = models.CharField(max_length=64, blank=True, default="")
    body_digest = models.CharField(max_length=64, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["endpoint", "event_id"], name="webhook_once_per_event"),
        ]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="webhook_dl_scope_idx"),
            models.Index(fields=["state", "next_attempt_at"], name="webhook_dl_due_idx"),
        ]


# ---------------------------------------------------------------- inbound (GHE-13 WF-04, WF-08)
class ClientState(models.TextChoices):
    PENDING = "pending", "Waiting for Zoiko's checks"     # no secret exists yet (T-43)
    ACTIVE = "active", "Active"
    SUSPENDED = "suspended", "Suspended"
    REVOKED = "revoked", "Revoked"


class InboundState(models.TextChoices):
    RECEIVED = "received", "Received"
    QUARANTINED = "quarantined", "Held for a person to look at"


class PartnerClient(CellScopedModel):
    """A partner's credential for SENDING to us. The key id names the customer it belongs to
    (`pc.<customer id>.<random>`), so the signature can be checked inside that customer only."""

    label = models.CharField(max_length=80)
    key_id = models.CharField(max_length=80)
    secret_enc = models.TextField()                           # sealed signing secret
    allowed_types = models.JSONField(default=list)            # event types it may send (prefixes)
    state = models.CharField(max_length=12, choices=ClientState.choices,
                             default=ClientState.PENDING)
    # {"identity"|"legal"|"security": {"by": actor ref, "note": str, "at": iso time}} (T-43)
    validation = models.JSONField(default=dict, blank=True)
    rate_per_minute = models.PositiveSmallIntegerField(default=60)
    # The public API (DEV-393): what this key may do there, and whether it is a SANDBOX key (which
    # only ever sees synthetic data). Older keys keep what they did: send events.
    scopes = models.JSONField(default=list, blank=True)
    environment = models.CharField(max_length=8, default="live")
    created_by_ref = models.CharField(max_length=22)
    # GHE-13 T-09 (DEV-765): the exact addresses an authorization may send the browser back to.
    redirect_uris = models.JSONField(default=list, blank=True)
    # GHE-13 T-27 (DEV-604): the partner organisation this sender speaks for. When set, a result it
    # sends answers only an order that went to that organisation: a colliding or mistaken order
    # reference from another source is held, never filed. Blank: a sender registered before this.
    speaks_for = models.CharField(max_length=22, blank=True, default="")
    last_used_at = models.DateTimeField(null=True, blank=True)
    # Who issues the patient numbers this system sends (HL7 PID-3), when the clinic has agreed one.
    # A message naming another issuer is held (GHE-06 AT-11). The numbers are never kept.
    patient_id_authority = models.CharField(max_length=60, blank=True, default="")
    # GHE-13 T-53 (DEV-457): a secret lasts a set time. Past it the key is refused with a stable
    # reason until rotated; the clinic's administrators are told before and when it runs out.
    # Keys issued before this have no end (None).
    secret_expires_at = models.DateTimeField(null=True, blank=True)
    expiry_warned_at = models.DateTimeField(null=True, blank=True)
    expired_alerted_at = models.DateTimeField(null=True, blank=True)
    # GHE-16 TC56 (DEV-459): the subprocessors the clinic approved, and a changed list the partner
    # stated that waits for approval (the key is held while it waits).
    subprocessors = models.JSONField(default=list, blank=True)
    proposed_subprocessors = models.JSONField(null=True, blank=True)
    subprocessors_proposed_at = models.DateTimeField(null=True, blank=True)
    # GHE-13 T-14 (DEV-503): after a rotation the old secret may keep working until this time, an
    # overlap the administrator chose when rotating (none by default). Sealed like the secret.
    previous_secret_enc = models.TextField(blank=True, default="")
    previous_secret_until = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        constraints = [models.UniqueConstraint(fields=["key_id"], name="partner_client_key_unique")]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="partner_client_scope_idx")]


class InboundEvent(CellScopedModel):
    """A message from a partner. Only checked messages are kept in full; a held one keeps its
    fingerprint and the reason. Nothing here changes any booking or record (DEV-131)."""

    client = models.ForeignKey(PartnerClient, on_delete=models.PROTECT, related_name="+")
    delivery_id = models.CharField(max_length=64)
    event_type = models.CharField(max_length=100, blank=True, default="")
    body_digest = models.CharField(max_length=64)             # SHA-256 of the exact bytes received
    body = models.TextField(blank=True, default="")           # kept only when it was accepted
    state = models.CharField(max_length=12, choices=InboundState.choices,
                             default=InboundState.RECEIVED)
    reason = models.CharField(max_length=32, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["client", "delivery_id"],
                                    name="inbound_once_per_delivery"),
        ]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="inbound_scope_idx"),
            models.Index(fields=["client", "created_at"], name="inbound_rate_idx"),
        ]


# ------------------------------------------------------------ FHIR quarantine (GHE-13 T-25, T-60)
class FhirQuarantineState(models.TextChoices):
    HELD = "held", "Held for staff review"
    DISCARDED = "discarded", "Discarded by staff"
    RESEND_REQUESTED = "resend_requested", "Resend requested by staff"
    RELEASED = "released", "Taken in after a retry"  # DEV-338
    SUPERSEDED = "superseded", "Closed: its order has moved on"  # DEV-585


class FhirQuarantine(CellScopedModel):
    """A FHIR resource that failed validation or mapping.

    Stored encrypted so no raw clinical data is kept in the clear.
    It creates NO clinical state: no request moves, no result appears,
    no one is notified. Clinic staff inspect it and can discard or ask
    the partner to resend (GHE-13 T-25, T-60; docs/FHIR-DESIGN.md).
    """

    client = models.ForeignKey(PartnerClient, on_delete=models.PROTECT, related_name="+")
    delivery_id = models.CharField(max_length=64)
    resource_type = models.CharField(max_length=64, blank=True, default="")
    partner_ref = models.CharField(max_length=64, blank=True, default="")
    body_digest = models.CharField(max_length=64)             # SHA-256 of the exact bytes received
    payload_enc = models.TextField()                          # encrypted raw JSON payload
    issues = models.JSONField(default=list)                   # Issue dicts (path, code, text)
    # The pinned profile package the message failed (fhir.UK_CORE_PACKAGE), when it was held for
    # its shape; blank when held for another reason (unreadable, wrong patient, no order). T-25.
    profile = models.CharField(max_length=64, blank=True, default="")
    state = models.CharField(max_length=20, choices=FhirQuarantineState.choices,
                             default=FhirQuarantineState.HELD)
    decided_by_ref = models.CharField(max_length=64, blank=True, default="")
    decision_note = models.CharField(max_length=300, blank=True, default="")
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["client", "delivery_id"],
                                    name="fhir_quarantine_once_per_delivery"),
        ]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="fhir_quar_scope_idx"),
            models.Index(fields=["state", "created_at"], name="fhir_quar_state_idx"),
        ]



class EgressPurpose(models.TextChoices):
    WEBHOOK = "webhook", "A customer's own webhook receiver"
    CONNECTOR = "connector", "A partner system a connector calls"


class EgressState(models.TextChoices):
    PROPOSED = "proposed", "Waiting for Zoiko's approval"
    APPROVED = "approved", "Approved"
    REFUSED = "refused", "Refused"
    REVOKED = "revoked", "Revoked"


class EgressPermit(CellScopedModel):
    """One outgoing address one customer may send to (DEV-384, GHE-09 SEC-07, GHE-13 webhook
    endpoint allowlist, GHE-22 AT-024). Kept in ZOIKO's platform tenant, like country packs: the
    customer asks (registering a webhook address does it), Zoiko's staff approve. Exact host names
    only, never wildcards. Nothing personal: a host, a customer id and who decided."""

    customer_ref = models.CharField(max_length=22)        # the customer's tenant public id
    host = models.CharField(max_length=253)                # lower case, exact
    purpose = models.CharField(max_length=10, choices=EgressPurpose.choices)
    state = models.CharField(max_length=10, choices=EgressState.choices,
                             default=EgressState.PROPOSED)
    proposed_by_ref = models.CharField(max_length=22)      # a platform login, or "customer"
    requested_by_label = models.CharField(max_length=128, blank=True, default="")
    decided_by_ref = models.CharField(max_length=22, blank=True, default="")
    decided_at = models.DateTimeField(null=True, blank=True)
    reason = models.CharField(max_length=300, blank=True, default="")
    # AT-23 (DEV-752): where the destination keeps the data, as named when it was approved. Empty
    # for a permit approved before this was recorded (those were all in an allowed country).
    data_country = models.CharField(max_length=2, blank=True, default="", db_default="")

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "customer_ref", "host", "purpose"],
                                    name="egress_permit_uq"),
        ]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="egress_scope_idx")]


# ------------------------------------- partner notices to patients (GHE-16 TC57-TC59, DEV-450)
class PartnerNotice(CellScopedModel):
    """A partner asked Zoiko to tell a patient something about one order (a FHIR
    CommunicationRequest), and what the partner later said happened (a FHIR Communication).

    Only Zoiko's own fixed wording is sent: the partner picks a notice, never the words. Kept in the
    clinic's space, beside the partner's key it came with. One per partner request id."""

    client = models.ForeignKey(PartnerClient, on_delete=models.PROTECT, related_name="+")
    partner_ref = models.CharField(max_length=64)             # the CommunicationRequest's id
    request_ref = models.CharField(max_length=22)             # exchange request (the order)
    person_ref = models.CharField(max_length=22)              # trust Person.public_id
    notice = models.CharField(max_length=32)                  # foundation.fhir.PARTNER_NOTICES
    priority = models.CharField(max_length=8, default="routine")
    # sent: the notice went to the patient. Then from the partner's Communication: delivered (they
    # reached the patient), not_delivered (they could not), or in_progress.
    state = models.CharField(max_length=16, default="sent")
    fact_ref = models.CharField(max_length=64, blank=True, default="")   # the Communication's id
    fact_status = models.CharField(max_length=16, blank=True, default="")
    fact_medium = models.CharField(max_length=32, blank=True, default="")
    fact_sent_at = models.DateTimeField(null=True, blank=True)
    fact_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["client", "partner_ref"],
                                    name="partner_notice_once_per_request"),
        ]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="partner_notice_scope_idx"),
            models.Index(fields=["request_ref"], name="partner_notice_request_idx"),
        ]


class ImagingEvidence(CellScopedModel):
    """Imaging evidence a partner filed for one order, by identity only (GHE-13 T-28, DEV-774): the
    study's DICOM UID, its version, the UIDs of its series, and the order and person it is for. No
    image and no description. One row per (study, version); the newest version is `current`, the
    ones it replaced are `superseded`."""

    client = models.ForeignKey(PartnerClient, on_delete=models.PROTECT, related_name="+")
    partner_ref = models.CharField(max_length=64)             # the ImagingStudy's id
    study_uid = models.CharField(max_length=64, db_index=True)
    version = models.PositiveIntegerField(default=1)
    request_ref = models.CharField(max_length=22)             # exchange request (the order)
    person_ref = models.CharField(max_length=22)              # trust Person.public_id
    series = models.JSONField(default=list)                   # the series UIDs
    state = models.CharField(max_length=12, default="current")
    digest = models.CharField(max_length=64)                  # of the message, for idempotence

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["cell_id", "tenant_id", "study_uid", "version"],
                                    name="imaging_one_row_per_version"),
        ]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="imaging_scope_idx"),
            models.Index(fields=["request_ref"], name="imaging_request_idx"),
        ]


class OAuthGrant(CellScopedModel):
    """One interactive authorization (GHE-13 T-09, DEV-765): a person who manages partners agreed
    that a partner app may act with some of its scopes. It is first a single-use CODE (kept only as
    a hash, 60 seconds) and, once exchanged with the PKCE verifier, an access TOKEN (kept only as a
    hash, one hour). The plain values are shown once and never stored."""

    client = models.ForeignKey(PartnerClient, on_delete=models.PROTECT, related_name="grants")
    code_hash = models.CharField(max_length=64, db_index=True)
    redirect_uri = models.CharField(max_length=300)
    code_challenge = models.CharField(max_length=64)
    scopes = models.JSONField(default=list)
    approved_by_ref = models.CharField(max_length=22)
    code_expires_at = models.DateTimeField()
    code_used_at = models.DateTimeField(null=True, blank=True)
    token_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="oauthgrant_scope_idx")]

