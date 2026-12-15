import django.db.models.deletion
import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


# GHE-15 benefits navigation (DEV-663): what an employer's programme supports, for its employees.
class Migration(migrations.Migration):

    dependencies = [
        ('programme', '0001_initial'),
    ]

    operations = [
        migrations.CreateModel(
            name='ProgrammeBenefits',
            fields=[
                ('id', models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ('public_id', models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ('cell_id', models.CharField(editable=False, max_length=32)),
                ('tenant_id', models.UUIDField(editable=False)),
                ('entity_version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('employer_tenant_ref', models.CharField(max_length=22)),
                ('employer_name', models.CharField(max_length=120)),
                ('categories', models.JSONField(default=list)),
                ('note', models.CharField(blank=True, default='', max_length=200)),
                ('updated_by_ref', models.CharField(max_length=22)),
                ('occupational_health_ref', models.CharField(blank=True, default='', max_length=22)),
                ('occupational_health_name', models.CharField(blank=True, default='', max_length=120)),
            ],
            options={
                'abstract': False,
                'indexes': [models.Index(fields=['cell_id', 'tenant_id'], name='programme_benefits_scope_idx')],
                'constraints': [models.UniqueConstraint(fields=('tenant_id', 'employer_tenant_ref'), name='programme_benefits_one_per_employer')],
            },
        ),
        EnableRLS("programme_programmebenefits"),
        # DEV-664: an employee's occupational-health handoff
        migrations.CreateModel(
            name='OccupationalHandoff',
            fields=[
                ('id', models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ('public_id', models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ('cell_id', models.CharField(editable=False, max_length=32)),
                ('tenant_id', models.UUIDField(editable=False)),
                ('entity_version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('provider_tenant_ref', models.CharField(max_length=22)),
                ('provider_name', models.CharField(max_length=120)),
                ('clinic_tenant_ref', models.CharField(max_length=22)),
                ('person_ref', models.CharField(max_length=22)),
                ('requested_by_ref', models.CharField(max_length=22)),
                ('state', models.CharField(choices=[('requested', 'Asked for by the employee'), ('accepted', 'Accepted by the provider, with a named owner'), ('declined', 'Declined by the provider'), ('withdrawn', 'Withdrawn by the employee')], default='requested', max_length=10)),
                ('shared_contact_enc', models.TextField(blank=True, default='')),
                ('owner_ref', models.CharField(blank=True, default='', max_length=22)),
                ('decided_by_ref', models.CharField(blank=True, default='', max_length=22)),
                ('decided_at', models.DateTimeField(blank=True, null=True)),
                ('decision_note', models.CharField(blank=True, default='', max_length=200)),
                ('link', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='handoffs', to='programme.programmelink')),
            ],
            options={
                'abstract': False,
                'indexes': [models.Index(fields=['cell_id', 'tenant_id'], name='programme_handoff_scope_idx'), models.Index(fields=['provider_tenant_ref', 'state'], name='programme_handoff_prov_idx')],
                'constraints': [models.UniqueConstraint(condition=models.Q(('state__in', ['requested', 'accepted'])), fields=('link',), name='programme_one_open_handoff')],
            },
        ),
        EnableRLS("programme_occupationalhandoff"),
    ]
