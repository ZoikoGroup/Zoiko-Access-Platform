import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [("workflow", "0004_partner_work")]

    operations = [
        migrations.CreateModel(
            name="Handoff",
            fields=[
                ("id", models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ("public_id", models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ("cell_id", models.CharField(editable=False, max_length=32)),
                ("tenant_id", models.UUIDField(editable=False)),
                ("entity_version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("person_ref", models.CharField(max_length=22)),
                ("organization_ref", models.CharField(max_length=22)),
                ("kind", models.CharField(max_length=12)),
                ("from_ref", models.CharField(max_length=22)),
                ("to_ref", models.CharField(max_length=22)),
                ("fallback_ref", models.CharField(blank=True, default="", max_length=22)),
                ("holder_ref", models.CharField(max_length=22)),
                ("tried_fallback", models.BooleanField(default=False)),
                ("state", models.CharField(choices=[("offered", "Offered, waiting for an answer"), ("accepted", "Accepted"), ("declined", "Declined"), ("timed_out", "Nobody answered in time"), ("cancelled", "Withdrawn by the sender")], default="offered", max_length=12)),
                ("note", models.CharField(max_length=300)),
                ("decline_reason", models.CharField(blank=True, default="", max_length=200)),
                ("offered_at", models.DateTimeField()),
                ("due_at", models.DateTimeField()),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                ("start_date", models.DateField(blank=True, null=True)),
                ("safeguarding_contact", models.CharField(blank=True, default="", max_length=120)),
            ],
            options={"abstract": False, "indexes": [
                models.Index(fields=["cell_id", "tenant_id"], name="handoff_scope_idx"),
                models.Index(fields=["holder_ref", "state"], name="handoff_holder_idx")]},
        ),
        EnableRLS("workflow_handoff"),
    ]
