from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('safety', '0004_hazard_controls'),
    ]

    operations = [
        migrations.AddField(
            model_name='intendedpurpose',
            name='rto_minutes',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
    ]
