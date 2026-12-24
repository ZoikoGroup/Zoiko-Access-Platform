from django.db import migrations, models


# GHE-18 G-08 (DEV-888): the verified risk control an incident's hand-off rests on. Open incidents
# with a hand-off recorded before have none: theirs must be recorded again before closing.
class Migration(migrations.Migration):

    dependencies = [
        ('trust', '0051_nations'),
    ]

    operations = [
        migrations.AddField(
            model_name='incident', name='handoff_control_ref',
            field=models.CharField(blank=True, default='', max_length=22)),
    ]
