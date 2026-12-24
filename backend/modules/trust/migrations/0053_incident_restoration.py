from django.db import migrations, models


# GHE-18 G-10 (DEV-889): who an incident affected, and the restoration email sent to them.
class Migration(migrations.Migration):

    dependencies = [
        ('trust', '0052_incident_handoff_control'),
    ]

    operations = [
        migrations.AddField(
            model_name='incident', name='affected',
            field=models.JSONField(blank=True, default=list)),
        migrations.AddField(
            model_name='incident', name='restoration_sent_at',
            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            model_name='incident', name='restoration_organizations',
            field=models.PositiveIntegerField(default=0)),
        migrations.AddField(
            model_name='incident', name='restoration_addresses',
            field=models.PositiveIntegerField(default=0)),
    ]
