from django.db import migrations, models


# GHE-16 TC29 (DEV-662): when the clinic's administrators were told nobody could be reached.
class Migration(migrations.Migration):

    dependencies = [
        ('orchestration', '0005_escalation_alerted'),
    ]

    operations = [
        migrations.AddField(
            model_name='escalation', name='raised_at',
            field=models.DateTimeField(blank=True, null=True)),
    ]
