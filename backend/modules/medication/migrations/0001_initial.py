import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    initial = True
    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Prescription",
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
                ("prescriber_ref", models.CharField(max_length=22)),
                ("medicine_name", models.CharField(max_length=120)),
                ("medicine_code", models.CharField(blank=True, default="", max_length=40)),
                ("dose_enc", models.TextField()),
                ("quantity", models.CharField(max_length=40)),
                ("source_ref", models.CharField(max_length=40)),
                ("state", models.CharField(choices=[("recorded", "Recorded, not sent"), ("sent", "Sent to a pharmacy"), ("cancelled", "Cancelled before sending")], default="recorded", max_length=10)),
                ("request_ref", models.CharField(blank=True, default="", max_length=22)),
            ],
            options={"abstract": False, "indexes": [
                models.Index(fields=["cell_id", "tenant_id"], name="prescription_scope_idx"),
                models.Index(fields=["person_ref"], name="prescription_person_idx")]},
        ),
        EnableRLS("medication_prescription"),
    ]
