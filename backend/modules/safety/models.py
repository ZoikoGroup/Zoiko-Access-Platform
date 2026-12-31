"""The hazard register (docs: `safety.hazard`, schema file 05 section A): Zoiko's safety records.

A hazard is a way the product could hurt someone. The docs seed 20 product hazards (H01 to H20) and
keep the AI hazards (HAI-01 to HAI-16) as a separate library. Each is assessed, independently
reviewed, and only then may its remaining risk be accepted. The scales below are NOT in the docs
(marked INFERRED in the register, DEV-103): severity and probability run 1 to 5, and the remaining
risk is low, medium or high.
"""

from __future__ import annotations

from django.db import models

from foundation.models import CellScopedModel


class Library(models.TextChoices):
    PRODUCT = "product", "Product hazards (H01 to H20)"
    AI = "ai", "AI hazards (HAI-01 to HAI-16)"


class HazardStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    VERIFIED = "VERIFIED", "Verified by an independent reviewer"
    REJECTED = "REJECTED", "Rejected by the reviewer"
    ACCEPTED = "ACCEPTED", "Remaining risk accepted"
    RETIRED = "RETIRED", "Retired"


class Hazard(CellScopedModel):
    ref_no = models.CharField(max_length=12)
    library = models.CharField(max_length=8, choices=Library.choices)
    title = models.CharField(max_length=120)
    hazardous_situation = models.CharField(max_length=500, blank=True, default="")
    exposure_path = models.CharField(max_length=300, blank=True, default="")
    affected_groups = models.CharField(max_length=200, blank=True, default="")
    severity = models.PositiveSmallIntegerField(default=0)  # 0 = not assessed yet, then 1 to 5
    probability = models.PositiveSmallIntegerField(default=0)  # 0 = not assessed yet, then 1 to 5
    basis_method = models.CharField(max_length=300, blank=True, default="")
    residual_risk = models.CharField(max_length=6, blank=True, default="")  # low, medium or high
    owner_ref = models.CharField(max_length=22, blank=True, default="")
    linked_build = models.CharField(max_length=100, blank=True, default="")
    assessed_by_ref = models.CharField(max_length=22, blank=True, default="")
    reviewer_ref = models.CharField(max_length=22, blank=True, default="")
    status = models.CharField(
        max_length=10, choices=HazardStatus.choices, default=HazardStatus.OPEN
    )

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["cell_id", "tenant_id", "ref_no"], name="hazard_ref_uq"
            ),
        ]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="hazard_scope_idx")]


class HazardEvent(CellScopedModel):
    """Every step of a hazard, with who and why. Append-only in the database."""

    hazard_ref = models.CharField(max_length=22)
    action = models.CharField(max_length=20)
    from_status = models.CharField(max_length=10)
    to_status = models.CharField(max_length=10)
    actor_ref = models.CharField(max_length=22)
    note = models.CharField(max_length=300, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id", "hazard_ref"], name="hazardevent_idx")
        ]


class Classification(models.TextChoices):
    """What a capability is FOR. There is no default: an unclassified capability cannot go live."""

    ADMINISTRATIVE = "administrative", "Administrative: booking, messages, paperwork"
    CLINICAL_SUPPORT = "clinical_support", "Clinical support: informs a person, decides nothing"
    REGULATED = "regulated", "Regulated: may be a medical device, needs a legal manufacturer"


class PurposeStatus(models.TextChoices):
    DRAFT = "draft", "Proposed"
    APPROVED = "approved", "Approved by a safety officer"
    SUPERSEDED = "superseded", "Replaced by a newer version"
    RETIRED = "retired", "Withdrawn"


class ManufacturerStatus(models.TextChoices):
    ACTIVE = "active", "On the register"
    RETIRED = "retired", "Taken off the register"


class LegalManufacturer(CellScopedModel):
    """A legal manufacturer a safety officer has checked (GHE-08 AT05, DEV-703). A regulated
    capability may be approved only with a name on this register. Never deleted."""

    name = models.CharField(max_length=120)
    key = models.CharField(max_length=120)           # the name lower-cased: one entry per name
    status = models.CharField(
        max_length=8, choices=ManufacturerStatus.choices, default=ManufacturerStatus.ACTIVE)
    added_by_ref = models.CharField(max_length=22)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "key"],
                                    condition=models.Q(status="active"),
                                    name="manufacturer_one_active"),
        ]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="manufacturer_scope_idx")]


class OperatorStatus(models.TextChoices):
    ACTIVE = "active", "On the register"
    RETIRED = "retired", "Taken off the register"


class CareOperator(CellScopedModel):
    """A care operator a safety officer has checked (GHE-08 AT06, DEV-707). A capability whose
    statement needs one may be approved only with a name on this register. Never deleted."""

    name = models.CharField(max_length=120)
    key = models.CharField(max_length=120)           # the name lower-cased: one entry per name
    status = models.CharField(
        max_length=8, choices=OperatorStatus.choices, default=OperatorStatus.ACTIVE)
    added_by_ref = models.CharField(max_length=22)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "key"],
                                    condition=models.Q(status="active"),
                                    name="care_operator_one_active"),
        ]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="care_operator_scope_idx")]


class IntendedPurpose(CellScopedModel):
    """A written statement of what one capability is for (GHE-08 AT01, AT05, AT07; DEV-184).

    Versioned and never edited: a change is a new version, and approving it supersedes the old one.
    Approval needs a safety officer who did not write it. A regulated capability also needs a legal
    manufacturer named before it can be approved.
    """

    capability = models.CharField(max_length=40)
    version = models.PositiveIntegerField(default=1)
    statement = models.CharField(max_length=500)
    classification = models.CharField(max_length=16, choices=Classification.choices)
    intended_users = models.CharField(max_length=200, blank=True, default="")
    # GHE-08 AT07 (DEV-620): role codes that may use it. Empty: anyone the roles already allow.
    allowed_roles = models.JSONField(default=list, blank=True)
    # GHE-08 AT07 (DEV-701): the specialties a DOCTOR must hold (checked, in date) to use the
    # capability. Empty: no limit. Other roles are limited by `allowed_roles` alone.
    allowed_specialties = models.JSONField(default=list, blank=True)
    # GHE-08 AT07 (DEV-702): the ages, in whole years, of the patients it is approved for. Empty:
    # no limit on that side. Applies to a patient using it for themselves.
    min_age = models.PositiveSmallIntegerField(null=True, blank=True)
    max_age = models.PositiveSmallIntegerField(null=True, blank=True)
    # GHE-08 AT07 (DEV-786): condition codes (see `conditions.CONDITIONS`) of patients it is NOT
    # approved for. A patient with a clinician-recorded flag for any of them is refused.
    excluded_conditions = models.JSONField(default=list, blank=True)
    # GHE-08 AT06 (DEV-707): the capability is used only with a care operator, who must be on the
    # register of care operators before the statement can be approved.
    care_operator_required = models.BooleanField(default=False)
    care_operator = models.CharField(max_length=120, blank=True, default="")
    legal_manufacturer = models.CharField(max_length=120, blank=True, default="")
    # GHE-08 AT02 (DEV-723): what the product is said to do in marketing. A version whose claim
    # differs from the approved one needs the same two-reviewer review as a change of class.
    marketing_claim = models.CharField(max_length=300, blank=True, default="")
    status = models.CharField(
        max_length=12, choices=PurposeStatus.choices, default=PurposeStatus.DRAFT)
    author_ref = models.CharField(max_length=22)
    approved_by_ref = models.CharField(max_length=22, blank=True, default="")
    # AT02: a version that changes the class of an approved capability needs two reviewers.
    reclassifies = models.BooleanField(default=False)
    first_reviewer_ref = models.CharField(max_length=22, blank=True, default="")
    note = models.CharField(max_length=300, blank=True, default="")      # why it was withdrawn
    # GHE-15 H-09 (DEV-471): how long the capability may be down before it must be back (its
    # recovery-time objective), approved with the statement. A clinical-support or regulated
    # capability cannot go into a release without one.
    rto_minutes = models.PositiveIntegerField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "capability", "version"],
                                    name="purpose_version_uq"),
            # one approved statement per capability at any time
            models.UniqueConstraint(fields=["tenant_id", "capability"],
                                    condition=models.Q(status="approved"),
                                    name="purpose_one_approved"),
        ]
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="purpose_scope_idx")]


class ControlKind(models.TextChoices):
    """What a control does (GHE-08 section 05: "an engineering preventive control, a detected
    failure, a mandatory fallback ... a monitoring signal")."""
    PREVENTIVE = "preventive", "Stops the harm happening"
    DETECTION = "detection", "Detects the failure when it happens"
    FALLBACK = "fallback", "A safe fallback when it does"
    MONITORING = "monitoring", "A signal someone watches"


class ControlState(models.TextChoices):
    PROPOSED = "proposed", "Proposed, waiting for an independent check"
    VERIFIED = "verified", "Verified by a second safety officer"
    WITHDRAWN = "withdrawn", "Withdrawn"


class HazardControl(CellScopedModel):
    """One risk control of one hazard, and the automated test that proves it (DEV-382, GHE-08
    SAF-12 and W05, GHE-19 `risk_control`): hazard -> control -> code -> test -> pass evidence.
    A second safety officer verifies it against the named build; a hazard's remaining risk can be
    accepted only with at least one verified control and none still waiting."""

    hazard_ref = models.CharField(max_length=22)
    control_no = models.CharField(max_length=8)                  # C-001, C-002 ... per customer
    kind = models.CharField(max_length=12, choices=ControlKind.choices)
    description = models.CharField(max_length=500)
    implementation = models.CharField(max_length=200)            # where: code, config or procedure
    test_ref = models.CharField(max_length=200)                  # tests/test_x.py::test_y
    state = models.CharField(max_length=10, choices=ControlState.choices,
                             default=ControlState.PROPOSED)
    proposed_by_ref = models.CharField(max_length=22)
    verified_by_ref = models.CharField(max_length=22, blank=True, default="")
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_build = models.CharField(max_length=64, blank=True, default="")
    evidence_note = models.CharField(max_length=300, blank=True, default="")
    withdrawn_by_ref = models.CharField(max_length=22, blank=True, default="")
    withdrawn_reason = models.CharField(max_length=300, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "control_no"], name="hazardcontrol_no_uq"),
        ]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id", "hazard_ref"], name="hazardcontrol_idx"),
        ]


class ProtocolStatus(models.TextChoices):
    PROPOSED = "proposed", "Waiting for approval"
    APPROVED = "approved", "In force"
    SUPERSEDED = "superseded", "Replaced by a newer one"
    REJECTED = "rejected", "Not approved"


class EscalationProtocol(CellScopedModel):
    """How long a clinical handoff may wait unanswered before the clinic administrator is told
    (GHE-18 E-10, DEV-741). Written and approved by safety officers, never the same person; the
    approved one is in force and the worker applies it whether or not anyone is using the API.
    Never edited or deleted: a change is a new revision."""

    revision = models.PositiveIntegerField()
    wait_hours = models.PositiveSmallIntegerField()
    basis = models.CharField(max_length=300)         # why this wait is safe, in the officer's words
    status = models.CharField(max_length=10, choices=ProtocolStatus.choices,
                              default=ProtocolStatus.PROPOSED)
    proposed_by_ref = models.CharField(max_length=22)
    decided_by_ref = models.CharField(max_length=22, blank=True, default="")
    decided_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True, default="")      # why it was not approved

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "revision"],
                                    name="escalation_protocol_revision_unique"),
            models.UniqueConstraint(fields=["tenant_id"], condition=models.Q(status="approved"),
                                    name="escalation_protocol_one_in_force"),
            models.UniqueConstraint(fields=["tenant_id"], condition=models.Q(status="proposed"),
                                    name="escalation_protocol_one_proposed"),
        ]
        indexes = [models.Index(fields=["cell_id", "tenant_id"],
                                name="escalation_protocol_scope_idx")]


class FlagStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    CLEARED = "cleared", "Cleared"


class PatientCondition(CellScopedModel):
    """A coded condition flag a treating clinician sets on a patient (GHE-08 AT07, DEV-786).

    Only a code from a short fixed list: no text, no date of diagnosis, no values. It exists so an
    approved statement can say "not approved for patients with this" and the server can refuse.
    Never deleted: clearing a flag keeps the row, marked cleared, with who cleared it."""

    person_ref = models.CharField(max_length=22)
    organization_ref = models.CharField(max_length=22)        # the clinic whose doctor set it
    code = models.CharField(max_length=24)
    status = models.CharField(max_length=8, choices=FlagStatus.choices, default=FlagStatus.ACTIVE)
    set_by_ref = models.CharField(max_length=22)
    cleared_by_ref = models.CharField(max_length=22, blank=True, default="")
    cleared_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "person_ref", "code"],
                                    condition=models.Q(status="active"),
                                    name="patient_condition_one_active"),
        ]
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="patient_condition_scope_idx"),
            models.Index(fields=["tenant_id", "person_ref"], name="patient_condition_person_idx"),
        ]
