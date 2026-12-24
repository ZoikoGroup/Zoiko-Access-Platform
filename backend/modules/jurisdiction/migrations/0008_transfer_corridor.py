import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):
    """A corridor for moving data between two countries, each approving on its own (AT-23)."""

    dependencies = [('jurisdiction', '0007_merge_owner_and_copies')]

    operations = [
        migrations.CreateModel(
            name='TransferCorridor',
            fields=[
                ('id', models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ('public_id', models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ('cell_id', models.CharField(editable=False, max_length=32)),
                ('tenant_id', models.UUIDField(editable=False)),
                ('entity_version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('source_country', models.CharField(max_length=2)),
                ('receiving_country', models.CharField(max_length=2)),
                ('purpose', models.CharField(max_length=20)),
                ('state', models.CharField(choices=[('requested', 'Waiting for approvals'), ('approved', 'Approved by both countries'), ('refused', 'Refused'), ('revoked', 'Ended')], default='requested', max_length=10)),
                ('requested_by_ref', models.CharField(max_length=22)),
                ('reason', models.CharField(blank=True, default='', max_length=300)),
                ('source_approved_by_ref', models.CharField(blank=True, default='', max_length=22)),
                ('source_approved_at', models.DateTimeField(blank=True, null=True)),
                ('receiving_approved_by_ref', models.CharField(blank=True, default='', max_length=22)),
                ('receiving_approved_at', models.DateTimeField(blank=True, null=True)),
                ('ended_by_ref', models.CharField(blank=True, default='', max_length=22)),
            ],
            options={
                'abstract': False,
                'indexes': [models.Index(fields=['cell_id', 'tenant_id'], name='corridor_scope_idx')],
                'constraints': [models.UniqueConstraint(condition=models.Q(('state__in', ['requested', 'approved'])), fields=('tenant_id', 'source_country', 'receiving_country', 'purpose'), name='jurisdiction_one_live_corridor')],
            },
        ),
        EnableRLS("jurisdiction_transfercorridor"),
    ]
