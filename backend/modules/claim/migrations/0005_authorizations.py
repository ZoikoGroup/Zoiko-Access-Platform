import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [("claim", "0004_claim_attachments_and_remittance")]

    operations = [
        migrations.AddField(model_name="claim", name="approved_minor", field=models.PositiveIntegerField(blank=True, null=True)),
        migrations.AddField(model_name="claim", name="authorization_ref", field=models.CharField(blank=True, default="", max_length=22)),
        migrations.CreateModel(
            name="Authorization",
            fields=[
                ("id", models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ("public_id", models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ("cell_id", models.CharField(editable=False, max_length=32)),
                ("tenant_id", models.UUIDField(editable=False)),
                ("entity_version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("auth_no", models.CharField(max_length=14)),
                ("from_tenant_ref", models.CharField(max_length=22)),
                ("from_name", models.CharField(max_length=120)),
                ("to_tenant_ref", models.CharField(max_length=22)),
                ("to_name", models.CharField(max_length=120)),
                ("person_ref", models.CharField(max_length=22)),
                ("member_enc", models.TextField()),
                ("member_tail", models.CharField(max_length=4)),
                ("category", models.CharField(max_length=40)),
                ("label", models.CharField(max_length=80)),
                ("state", models.CharField(choices=[("requested", "Waiting for the payer"), ("info_needed", "The payer needs more information"), ("approved", "Approved"), ("declined", "Declined")], default="requested", max_length=12)),
                ("payer_ref", models.CharField(blank=True, default="", max_length=40)),
                ("valid_until", models.DateField(blank=True, null=True)),
                ("reason", models.CharField(blank=True, default="", max_length=40)),
                ("info_needed", models.CharField(blank=True, default="", max_length=24)),
                ("created_by_ref", models.CharField(max_length=22)),
                ("decided_by_ref", models.CharField(blank=True, default="", max_length=22)),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={"abstract": False, "indexes": [models.Index(fields=["cell_id", "tenant_id"], name="authorization_scope_idx")]},
        ),
        EnableRLS("claim_authorization"),
    ]
