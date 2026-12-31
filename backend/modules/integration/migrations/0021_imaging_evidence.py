import django.db.models.deletion
import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):
    """Imaging evidence by identity: the study UID, version and series of a partner's study (T-28)."""

    dependencies = [('integration', '0020_oauth')]

    operations = [
        migrations.CreateModel(
            name='ImagingEvidence',
            fields=[
                ('id', models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ('public_id', models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ('cell_id', models.CharField(editable=False, max_length=32)),
                ('tenant_id', models.UUIDField(editable=False)),
                ('entity_version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('partner_ref', models.CharField(max_length=64)),
                ('study_uid', models.CharField(db_index=True, max_length=64)),
                ('version', models.PositiveIntegerField(default=1)),
                ('request_ref', models.CharField(max_length=22)),
                ('person_ref', models.CharField(max_length=22)),
                ('series', models.JSONField(default=list)),
                ('state', models.CharField(default='current', max_length=12)),
                ('digest', models.CharField(max_length=64)),
                ('client', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='integration.partnerclient')),
            ],
            options={
                'abstract': False,
                'indexes': [models.Index(fields=['cell_id', 'tenant_id'], name='imaging_scope_idx'), models.Index(fields=['request_ref'], name='imaging_request_idx')],
                'constraints': [models.UniqueConstraint(fields=('cell_id', 'tenant_id', 'study_uid', 'version'), name='imaging_one_row_per_version')],
            },
        ),
        EnableRLS("integration_imagingevidence"),
    ]
