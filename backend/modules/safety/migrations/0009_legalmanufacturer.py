import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [
        ('safety', '0008_intendedpurpose_age_limits'),
    ]

    operations = [
        migrations.CreateModel(
            name='LegalManufacturer',
            fields=[
                ('id', models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ('public_id', models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ('cell_id', models.CharField(editable=False, max_length=32)),
                ('tenant_id', models.UUIDField(editable=False)),
                ('entity_version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('name', models.CharField(max_length=120)),
                ('key', models.CharField(max_length=120)),
                ('status', models.CharField(choices=[('active', 'On the register'), ('retired', 'Taken off the register')], default='active', max_length=8)),
                ('added_by_ref', models.CharField(max_length=22)),
            ],
            options={
                'abstract': False,
                'indexes': [models.Index(fields=['cell_id', 'tenant_id'], name='manufacturer_scope_idx')],
                'constraints': [models.UniqueConstraint(condition=models.Q(('status', 'active')), fields=('tenant_id', 'key'), name='manufacturer_one_active')],
            },
        ),
        EnableRLS("safety_legalmanufacturer"),
    ]
