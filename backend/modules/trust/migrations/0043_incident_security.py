from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('trust', '0042_incident_partner_ref'),
    ]

    operations = [
        migrations.AddField(
            model_name='incident',
            name='security',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='incident',
            name='co_acknowledged_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='incident',
            name='co_acknowledged_by_ref',
            field=models.CharField(blank=True, default='', max_length=22),
        ),
    ]
