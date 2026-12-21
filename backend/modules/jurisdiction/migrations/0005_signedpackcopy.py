import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [
        ('jurisdiction', '0004_one_pack_system'),
    ]

    operations = [
        migrations.CreateModel(
            name='SignedPackCopy',
            fields=[
                ('id', models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ('public_id', models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ('cell_id', models.CharField(editable=False, max_length=32)),
                ('tenant_id', models.UUIDField(editable=False)),
                ('entity_version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('pack_ref', models.CharField(max_length=64)),
                ('revision', models.PositiveIntegerField()),
                ('country', models.CharField(max_length=2)),
                ('service', models.CharField(max_length=40)),
                ('manifest', models.JSONField(default=dict)),
                ('signature', models.CharField(max_length=100)),
                ('signing_key_id', models.CharField(max_length=16)),
            ],
            options={
                'abstract': False,
                'indexes': [models.Index(fields=['cell_id', 'tenant_id'], name='jurisdiction_copy_scope_idx')],
                'constraints': [models.UniqueConstraint(fields=('tenant_id', 'pack_ref', 'revision'), name='jurisdiction_one_copy_per_revision')],
            },
        ),
        EnableRLS("jurisdiction_signedpackcopy"),
    ]
