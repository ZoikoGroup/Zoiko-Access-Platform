import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [("trust", "0035_site_region_privileges")]

    operations = [
        migrations.AddField(model_name="organization", name="urgent_contact",
                            field=models.CharField(blank=True, default="", max_length=80)),
        migrations.AddField(model_name="organization", name="urgent_contact_confirmed_at",
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AlterField(
            model_name="carerelationship", name="basis",
            field=models.CharField(choices=[("care_team", "Care team assignment"), ("referral", "Referral"), ("appointment", "Appointment"), ("emergency", "Emergency access (ends by itself, DEV-379)")], max_length=16)),
        migrations.CreateModel(
            name="EmergencyAccess",
            fields=[
                ("id", models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ("public_id", models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ("cell_id", models.CharField(editable=False, max_length=32)),
                ("tenant_id", models.UUIDField(editable=False)),
                ("entity_version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("actor_ref", models.CharField(max_length=22)),
                ("person_ref", models.CharField(max_length=22)),
                ("organization_ref", models.CharField(max_length=22)),
                ("reason", models.CharField(max_length=20)),
                ("note", models.CharField(max_length=300)),
                ("started_at", models.DateTimeField()),
                ("expires_at", models.DateTimeField()),
                ("reviewed_by_ref", models.CharField(blank=True, default="", max_length=22)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("outcome", models.CharField(blank=True, default="", max_length=16)),
                ("review_note", models.CharField(blank=True, default="", max_length=300)),
            ],
            options={"abstract": False, "indexes": [
                models.Index(fields=["cell_id", "tenant_id"], name="emergency_scope_idx"),
                models.Index(fields=["person_ref"], name="emergency_person_idx")]},
        ),
        EnableRLS("trust_emergencyaccess"),
    ]
