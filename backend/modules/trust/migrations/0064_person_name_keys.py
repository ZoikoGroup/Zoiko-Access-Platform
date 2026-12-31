import foundation.ids
import foundation.timeutil
import django.db.models.deletion
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [
        ('trust', '0063_sso_outage'),
    ]

    operations = [
        migrations.CreateModel(
            name='PersonNameKey',
            fields=[
                ('id', models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ('public_id', models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ('cell_id', models.CharField(editable=False, max_length=32)),
                ('tenant_id', models.UUIDField(editable=False)),
                ('entity_version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('key', models.CharField(max_length=64)),
                ('person', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='name_keys', to='trust.person')),
            ],
            options={
                'indexes': [models.Index(fields=['cell_id', 'tenant_id'], name='namekey_scope_idx'), models.Index(fields=['tenant_id', 'key'], name='namekey_lookup_idx')],
                'abstract': False,
            },
        ),
        EnableRLS("trust_personnamekey"),
    ]
