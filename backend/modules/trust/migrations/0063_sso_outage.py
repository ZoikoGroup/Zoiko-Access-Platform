from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('trust', '0062_support_working_from')]
    operations = [
        migrations.AddField(
            model_name='tenant', name='sso_outage_until',
            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            model_name='tenant', name='sso_outage_reason',
            field=models.CharField(blank=True, default='', max_length=300, db_default='')),
    ]
