import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):

    dependencies = [
        ('safety', '0011_marketing_claim'),
    ]

    operations = [
        migrations.CreateModel(
            name='EscalationProtocol',
            fields=[
                ('id', models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ('public_id', models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ('cell_id', models.CharField(editable=False, max_length=32)),
                ('tenant_id', models.UUIDField(editable=False)),
                ('entity_version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('revision', models.PositiveIntegerField()),
                ('wait_hours', models.PositiveSmallIntegerField()),
                ('basis', models.CharField(max_length=300)),
                ('status', models.CharField(choices=[('proposed', 'Waiting for approval'), ('approved', 'In force'), ('superseded', 'Replaced by a newer one'), ('rejected', 'Not approved')], default='proposed', max_length=10)),
                ('proposed_by_ref', models.CharField(max_length=22)),
                ('decided_by_ref', models.CharField(blank=True, default='', max_length=22)),
                ('decided_at', models.DateTimeField(blank=True, null=True)),
                ('note', models.CharField(blank=True, default='', max_length=200)),
            ],
            options={
                'abstract': False,
                'indexes': [models.Index(fields=['cell_id', 'tenant_id'], name='escalation_protocol_scope_idx')],
                'constraints': [
                    models.UniqueConstraint(fields=('tenant_id', 'revision'), name='escalation_protocol_revision_unique'),
                    models.UniqueConstraint(condition=models.Q(('status', 'approved')), fields=('tenant_id',), name='escalation_protocol_one_in_force'),
                    models.UniqueConstraint(condition=models.Q(('status', 'proposed')), fields=('tenant_id',), name='escalation_protocol_one_proposed'),
                ],
            },
        ),
        EnableRLS("safety_escalationprotocol"),
    ]
