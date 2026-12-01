from django.db import models

from foundation.models import CellScopedModel


class PlanStatus(models.TextChoices):
    ACTIVE = "active", "In use"
    CLOSED = "closed", "Closed"


class CarePlan(CellScopedModel):
    """A patient's care plan (DEV-386). The goals are clinical, so they are kept encrypted. Every
    change of goals is a new version, and the earlier versions are kept."""

    person_ref = models.CharField(max_length=22)
    organization_ref = models.CharField(max_length=22)
    title = models.CharField(max_length=120)
    goals_enc = models.TextField()
    version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=8, choices=PlanStatus.choices, default=PlanStatus.ACTIVE)
    created_by_ref = models.CharField(max_length=22)
    changed_by_ref = models.CharField(max_length=22)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="careplan_scope_idx"),
                   models.Index(fields=["person_ref"], name="careplan_person_idx")]


class CarePlanVersion(CellScopedModel):
    """An earlier version of a plan's goals, kept when they change."""

    plan = models.ForeignKey(CarePlan, on_delete=models.PROTECT, related_name="versions")
    version = models.PositiveIntegerField()
    goals_enc = models.TextField()
    changed_by_ref = models.CharField(max_length=22)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="careplanver_scope_idx")]


class TaskStatus(models.TextChoices):
    OPEN = "open", "To do"
    DONE = "done", "Done"
    CANCELLED = "cancelled", "No longer needed"


class CareTask(CellScopedModel):
    """One task of a plan, owned by a named person at the clinic or by the patient."""

    plan = models.ForeignKey(CarePlan, on_delete=models.PROTECT, related_name="tasks")
    title = models.CharField(max_length=160)
    owner_kind = models.CharField(max_length=8)              # staff | patient
    owner_ref = models.CharField(max_length=22, blank=True, default="")
    due_on = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=TaskStatus.choices, default=TaskStatus.OPEN)
    done_by_ref = models.CharField(max_length=22, blank=True, default="")
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="caretask_scope_idx")]
