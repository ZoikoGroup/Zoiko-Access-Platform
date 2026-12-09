from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('trust', '0041_incident_reporting'),
    ]

    operations = [
        migrations.AddField(
            model_name='incident',
            name='partner_ref',
            field=models.CharField(blank=True, default='', max_length=22),
        ),
    ]
