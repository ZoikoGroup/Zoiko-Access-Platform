import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [
        ('jurisdiction', '0005_signedpackcopy'),
    ]

    operations = [
        migrations.CreateModel(
            name='PackOwner',
            fields=[
                ('id', models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ('public_id', models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ('cell_id', models.CharField(editable=False, max_length=32)),
                ('tenant_id', models.UUIDField(editable=False)),
                ('entity_version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('pack_ref', models.CharField(max_length=64)),
                ('owner_ref', models.CharField(max_length=22)),
            ],
            options={
                'abstract': False,
                'indexes': [models.Index(fields=['cell_id', 'tenant_id'], name='jurisdiction_owner_scope_idx')],
                'constraints': [models.UniqueConstraint(fields=('tenant_id', 'pack_ref'), name='jurisdiction_one_owner_per_pack')],
            },
        ),
        EnableRLS("jurisdiction_packowner"),
    ]
