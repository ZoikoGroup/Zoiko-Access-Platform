import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [("connector", "0003_certification")]

    operations = [
        migrations.CreateModel(
            name="CertificationApplication",
            fields=[
                ("id", models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ("public_id", models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ("cell_id", models.CharField(editable=False, max_length=32)),
                ("tenant_id", models.UUIDField(editable=False)),
                ("entity_version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("applicant_tenant_ref", models.CharField(max_length=22)),
                ("applicant_name", models.CharField(max_length=200)),
                ("applicant_actor_ref", models.CharField(max_length=22)),
                ("connector_key", models.CharField(max_length=64)),
                ("profile_version", models.CharField(max_length=32)),
                ("note", models.CharField(blank=True, default="", max_length=300)),
                ("status", models.CharField(choices=[("submitted", "Waiting for Zoiko"), ("accepted", "Accepted: in certification"), ("declined", "Declined")], default="submitted", max_length=10)),
                ("decided_by_ref", models.CharField(blank=True, default="", max_length=22)),
                ("decision_note", models.CharField(blank=True, default="", max_length=300)),
            ],
            options={
                "abstract": False,
                "indexes": [models.Index(fields=["cell_id", "tenant_id"], name="connector_app_scope_idx")],
                "constraints": [models.UniqueConstraint(condition=models.Q(status="submitted"), fields=("tenant_id", "applicant_tenant_ref", "connector_key", "profile_version"), name="connector_one_open_application")],
            },
        ),
        EnableRLS("connector_certificationapplication"),
    ]
