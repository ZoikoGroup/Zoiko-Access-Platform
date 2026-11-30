import django.db.models.deletion
import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [("exchange", "0009_result_values")]

    operations = [
        migrations.CreateModel(
            name="ResultFile",
            fields=[
                ("id", models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ("public_id", models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ("cell_id", models.CharField(editable=False, max_length=32)),
                ("tenant_id", models.UUIDField(editable=False)),
                ("entity_version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("result_version", models.PositiveIntegerField(default=1)),
                ("name", models.CharField(max_length=100)),
                ("content_type", models.CharField(max_length=40)),
                ("size", models.PositiveIntegerField()),
                ("digest", models.CharField(max_length=64)),
                ("content_enc", models.TextField()),
                ("uploaded_by_ref", models.CharField(max_length=22)),
                ("request", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="files", to="exchange.exchangerequest")),
            ],
            options={
                "abstract": False,
                "indexes": [models.Index(fields=["cell_id", "tenant_id"], name="resultfile_scope_idx"), models.Index(fields=["request"], name="resultfile_request_idx")],
            },
        ),
        EnableRLS("exchange_resultfile"),
    ]
