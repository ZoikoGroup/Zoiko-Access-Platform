from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('trust', '0060_merge_quiet_hours'),
    ]

    operations = [
        migrations.AddField(
            model_name='organization',
            name='urgent_channels',
            field=models.JSONField(blank=True, null=True),
        ),
    ]
