"""maruthi (merged 30 Nov 2026): withdrawn reports, review again after a correction, a pharmacy's
own outcome, and results held when their order or patient does not match (built on main's 0013)."""
import django.db.models.deletion
import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [("exchange", "0013_result_disputes")]

    operations = [
        migrations.AddField(model_name="exchangerequest", name="withdrawn_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="exchangerequest", name="withdrawn_reason", field=models.CharField(blank=True, default="", max_length=200)),
        migrations.AddField(model_name="exchangerequest", name="needs_rereview", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="exchangerequest", name="previous_reviewer_ref", field=models.CharField(blank=True, default="", max_length=22)),
        migrations.AddField(model_name="exchangerequest", name="fulfilment", field=models.CharField(blank=True, default="", max_length=20)),
                migrations.CreateModel(
            name="HeldResult",
            fields=[
                ("id", models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ("public_id", models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ("cell_id", models.CharField(editable=False, max_length=32)),
                ("tenant_id", models.UUIDField(editable=False)),
                ("entity_version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("reason", models.CharField(max_length=20)),
                ("payload_enc", models.TextField()),
                ("delivered_by_ref", models.CharField(max_length=22)),
                ("status", models.CharField(choices=[("held", "Held: does not match"), ("proposed", "Release proposed, waiting for a second person"), ("released", "Released to the request"), ("rejected", "Sent back to the partner")], default="held", max_length=10)),
                ("proposed_by_ref", models.CharField(blank=True, default="", max_length=22)),
                ("decided_by_ref", models.CharField(blank=True, default="", max_length=22)),
                ("note", models.CharField(blank=True, default="", max_length=200)),
                ("request", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="held", to="exchange.exchangerequest")),
            ],
            options={"abstract": False, "indexes": [models.Index(fields=["cell_id", "tenant_id"], name="heldresult_scope_idx")]},
        ),
        EnableRLS("exchange_heldresult"),
    ]
