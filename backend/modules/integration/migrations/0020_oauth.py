import django.db.models.deletion
import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS


class Migration(migrations.Migration):
    """Interactive authorization for partner apps: redirect addresses and the grants (T-09)."""

    dependencies = [('integration', '0019_permit_data_country')]

    operations = [
        migrations.AddField(
            model_name='partnerclient', name='redirect_uris',
            field=models.JSONField(blank=True, default=list)),
        migrations.CreateModel(
            name='OAuthGrant',
            fields=[
                ('id', models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True, serialize=False)),
                ('public_id', models.CharField(default=foundation.ids.new_public_id, editable=False, max_length=22, unique=True)),
                ('cell_id', models.CharField(editable=False, max_length=32)),
                ('tenant_id', models.UUIDField(editable=False)),
                ('entity_version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code_hash', models.CharField(db_index=True, max_length=64)),
                ('redirect_uri', models.CharField(max_length=300)),
                ('code_challenge', models.CharField(max_length=64)),
                ('scopes', models.JSONField(default=list)),
                ('approved_by_ref', models.CharField(max_length=22)),
                ('code_expires_at', models.DateTimeField()),
                ('code_used_at', models.DateTimeField(blank=True, null=True)),
                ('token_hash', models.CharField(blank=True, db_index=True, default='', max_length=64)),
                ('token_expires_at', models.DateTimeField(blank=True, null=True)),
                ('revoked_at', models.DateTimeField(blank=True, null=True)),
                ('client', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='grants', to='integration.partnerclient')),
            ],
            options={
                'abstract': False,
                'indexes': [models.Index(fields=['cell_id', 'tenant_id'], name='oauthgrant_scope_idx')],
            },
        ),
        EnableRLS("integration_oauthgrant"),
    ]
