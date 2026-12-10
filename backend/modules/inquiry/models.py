"""A request from the public website to talk to Zoiko (DEV-451). Kept in Zoiko's own platform
space, never in a customer's. The person's name, email, phone and message are sealed."""
from __future__ import annotations

from django.db import models

from foundation.models import CellScopedModel


class Inquiry(CellScopedModel):
    kind = models.CharField(max_length=16)                    # services.KINDS
    topic = models.CharField(max_length=16, default="demo")   # demo or partner
    organization = models.CharField(max_length=120)
    city = models.CharField(max_length=80, blank=True, default="")
    name_enc = models.TextField()
    email_enc = models.TextField()
    phone_enc = models.TextField(blank=True, default="")
    message_enc = models.TextField(blank=True, default="")
    email_digest = models.CharField(max_length=64)            # to spot a repeat without opening it
    consent_text = models.CharField(max_length=16)            # which consent wording they agreed to
    status = models.CharField(max_length=12, default="new")   # new, contacted, closed
    note = models.CharField(max_length=300, blank=True, default="")
    handled_by_ref = models.CharField(max_length=22, blank=True, default="")
    handled_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="inquiry_scope_idx"),
            models.Index(fields=["status", "created_at"], name="inquiry_status_idx"),
            models.Index(fields=["email_digest", "created_at"], name="inquiry_repeat_idx"),
        ]
