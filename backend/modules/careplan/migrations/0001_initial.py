import django.db.models.deletion
import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    initial = True
    dependencies = []

    operations = [
        migrations.CreateModel(
            name="CarePlan",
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
                ("title", models.CharField(max_length=120)),
                ("goals_enc", models.TextField()),
                ("version", models.PositiveIntegerField(default=1)),
                ("status", models.CharField(choices=[("active", "In use"), ("closed", "Closed")], default="active", max_length=8)),
                ("created_by_ref", models.CharField(max_length=22)),
                ("changed_by_ref", models.CharField(max_length=22)),
            ],
            options={"abstract": False, "indexes": [models.Index(fields=["cell_id", "tenant_id"], name="careplan_scope_idx"), models.Index(fields=["person_ref"], name="careplan_person_idx")]},
        ),
        migrations.CreateModel(
            name="CarePlanVersion",
            fields=[
                ("id", models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ("public_id", models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ("cell_id", models.CharField(editable=False, max_length=32)),
                ("tenant_id", models.UUIDField(editable=False)),
                ("entity_version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("version", models.PositiveIntegerField()),
                ("goals_enc", models.TextField()),
                ("changed_by_ref", models.CharField(max_length=22)),
                ("plan", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="versions", to="careplan.careplan")),
            ],
            options={"abstract": False, "indexes": [models.Index(fields=["cell_id", "tenant_id"], name="careplanver_scope_idx")]},
        ),
        migrations.CreateModel(
            name="CareTask",
            fields=[
                ("id", models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ("public_id", models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ("cell_id", models.CharField(editable=False, max_length=32)),
                ("tenant_id", models.UUIDField(editable=False)),
                ("entity_version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("title", models.CharField(max_length=160)),
                ("owner_kind", models.CharField(max_length=8)),
                ("owner_ref", models.CharField(blank=True, default="", max_length=22)),
                ("due_on", models.DateField(blank=True, null=True)),
                ("status", models.CharField(choices=[("open", "To do"), ("done", "Done"), ("cancelled", "No longer needed")], default="open", max_length=10)),
                ("done_by_ref", models.CharField(blank=True, default="", max_length=22)),
                ("done_at", models.DateTimeField(blank=True, null=True)),
                ("plan", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="tasks", to="careplan.careplan")),
            ],
            options={"abstract": False, "indexes": [models.Index(fields=["cell_id", "tenant_id"], name="caretask_scope_idx")]},
        ),
        EnableRLS("careplan_careplan"),
        EnableRLS("careplan_careplanversion"),
        EnableRLS("careplan_caretask"),
    ]
