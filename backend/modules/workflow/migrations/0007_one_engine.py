"""One workflow engine (DEV-370): pathways written by a clinic administrator now run on the same
tables as the product's journeys. The former `orchestration` module's tables are dropped (its
instances in a development database are not carried over)."""
import django.db.models.deletion
import foundation.ids
import foundation.timeutil
from django.db import migrations, models
from django.db.models import Q

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [("workflow", "0006_business_hours")]

    operations = [
        migrations.CreateModel(
            name="PathwayDefinition",
            fields=[
                ("id", models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ("public_id", models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ("cell_id", models.CharField(editable=False, max_length=32)),
                ("tenant_id", models.UUIDField(editable=False)),
                ("entity_version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("key", models.CharField(max_length=64)),
                ("version", models.PositiveIntegerField(default=1)),
                ("journey", models.CharField(max_length=64)),
                ("path", models.JSONField(default=list)),
                ("timer_policies", models.JSONField(default=list)),
                ("required_capabilities", models.JSONField(default=list)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("published", "Published (cannot change)"), ("retired", "Retired (no new instances)")], default="draft", max_length=10)),
                ("content_hash", models.CharField(max_length=64)),
                ("created_by_ref", models.CharField(max_length=22)),
                ("published_by_ref", models.CharField(blank=True, default="", max_length=22)),
            ],
            options={
                "abstract": False,
                "indexes": [models.Index(fields=["cell_id", "tenant_id"], name="wfpath_scope_idx")],
                "constraints": [models.UniqueConstraint(fields=("tenant_id", "key", "version"), name="wfpath_key_version_unique")],
            },
        ),
        EnableRLS("workflow_pathwaydefinition"),
        migrations.AlterField(
            model_name="workflowinstance", name="definition",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="instances", to="workflow.workflowdefinition")),
        migrations.AddField(
            model_name="workflowinstance", name="pathway",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="instances", to="workflow.pathwaydefinition")),
        migrations.AddField(model_name="workflowinstance", name="pathway_key", field=models.CharField(blank=True, default="", max_length=64)),
        migrations.AddField(model_name="workflowinstance", name="overlay", field=models.CharField(choices=[("clear", "Clear"), ("at_risk", "At risk"), ("exception", "Exception"), ("reconciling", "Reconciling with the source")], default="clear", max_length=12)),
        migrations.AddField(model_name="workflowinstance", name="blocked_from", field=models.CharField(blank=True, default="", max_length=40)),
        migrations.AddField(model_name="workflowinstance", name="blocked_owner_ref", field=models.CharField(blank=True, default="", max_length=22)),
        migrations.AddField(model_name="workflowinstance", name="closure_digest", field=models.CharField(blank=True, default="", max_length=64)),
        migrations.AddField(model_name="workflowinstance", name="start_key", field=models.CharField(blank=True, default="", max_length=64)),
        migrations.AddField(model_name="workflowinstance", name="start_digest", field=models.CharField(blank=True, default="", max_length=64)),
        migrations.AddConstraint(
            model_name="workflowinstance",
            constraint=models.UniqueConstraint(condition=Q(status="running") & ~Q(pathway_key=""), fields=("tenant_id", "pathway_key", "subject_ref"), name="wfinst_one_live_pathway")),
        migrations.AddConstraint(
            model_name="workflowinstance",
            constraint=models.UniqueConstraint(condition=~Q(start_key=""), fields=("tenant_id", "start_key"), name="wfinst_start_key_unique")),
        migrations.AddConstraint(
            model_name="workflowinstance",
            constraint=models.CheckConstraint(condition=Q(definition__isnull=False, pathway__isnull=True) | Q(definition__isnull=True, pathway__isnull=False), name="wfinst_journey_or_pathway")),
        migrations.AddField(model_name="workflowtransition", name="overlay_after", field=models.CharField(blank=True, default="", max_length=12)),
        migrations.AddField(model_name="workflowtransition", name="role_code", field=models.CharField(blank=True, default="", max_length=8)),
        migrations.AddField(model_name="workflowtransition", name="purpose", field=models.CharField(blank=True, default="", max_length=32)),
        migrations.AddField(model_name="workflowtransition", name="note", field=models.CharField(blank=True, default="", max_length=300)),
        migrations.AddField(model_name="workflowtransition", name="idempotency_key", field=models.CharField(blank=True, default="", max_length=64)),
        migrations.AddField(model_name="workflowtransition", name="definition_version", field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name="workflowtransition", name="policy_digest", field=models.CharField(blank=True, default="", max_length=64)),
        migrations.AddField(model_name="workflowtransition", name="decision_ref", field=models.CharField(blank=True, default="", max_length=40)),
        migrations.AddConstraint(
            model_name="workflowtransition",
            constraint=models.UniqueConstraint(condition=~Q(idempotency_key=""), fields=("instance", "idempotency_key"), name="wftrans_idempotent")),
        migrations.AddField(model_name="workflowtimer", name="kind", field=models.CharField(blank=True, default="", max_length=32)),
        migrations.AddField(model_name="workflowtimer", name="owner_ref", field=models.CharField(blank=True, default="", max_length=22)),
        migrations.AddField(model_name="workflowexception", name="owner_ref", field=models.CharField(blank=True, default="", max_length=22)),
        migrations.AddField(model_name="workflowexception", name="attempts", field=models.PositiveSmallIntegerField(default=0)),
        migrations.RunSQL(
            "DROP TABLE IF EXISTS orchestration_escalation, orchestration_workflowtimer, "
            "orchestration_transition, orchestration_workflowinstance, "
            "orchestration_workflowdefinition CASCADE; "
            "DELETE FROM django_migrations WHERE app = 'orchestration';",
            migrations.RunSQL.noop),
    ]
