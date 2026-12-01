import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [("comms", "0008_report_schedule")]

    operations = [
        migrations.CreateModel(
            name="UrgentFailure",
            fields=[
                ("id", models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ("public_id", models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ("cell_id", models.CharField(editable=False, max_length=32)),
                ("tenant_id", models.UUIDField(editable=False)),
                ("entity_version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("orderer_ref", models.CharField(max_length=22)),
                ("request_ref", models.CharField(blank=True, default="", max_length=22)),
                ("resolved_by_ref", models.CharField(blank=True, default="", max_length=22)),
                ("resolved_at", models.DateTimeField(blank=True, null=True)),
                ("note", models.CharField(blank=True, default="", max_length=200)),
            ],
            options={"abstract": False, "indexes": [models.Index(fields=["cell_id", "tenant_id"], name="urgentfail_scope_idx")]},
        ),
        EnableRLS("comms_urgentfailure"),
    ]
