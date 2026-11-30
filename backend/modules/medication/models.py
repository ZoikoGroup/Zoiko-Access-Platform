from django.db import models

from foundation.models import CellScopedModel


class PrescriptionState(models.TextChoices):
    RECORDED = "recorded", "Recorded, not sent"
    SENT = "sent", "Sent to a pharmacy"
    CANCELLED = "cancelled", "Cancelled before sending"


class Prescription(CellScopedModel):
    """A prescription the doctor issued in their own clinical system (DEV-385). What the pharmacy
    did with it is the pharmacy's own word, kept on the request it was sent with."""

    person_ref = models.CharField(max_length=22)
    organization_ref = models.CharField(max_length=22)
    prescriber_ref = models.CharField(max_length=22)
    medicine_name = models.CharField(max_length=120)
    medicine_code = models.CharField(max_length=40, blank=True, default="")
    dose_enc = models.TextField()
    quantity = models.CharField(max_length=40)
    source_ref = models.CharField(max_length=40)          # the reference in the doctor's system
    state = models.CharField(max_length=10, choices=PrescriptionState.choices,
                             default=PrescriptionState.RECORDED)
    request_ref = models.CharField(max_length=22, blank=True, default="")   # the pharmacy request

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="prescription_scope_idx"),
            models.Index(fields=["person_ref"], name="prescription_person_idx"),
        ]
