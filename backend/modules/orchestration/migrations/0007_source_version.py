from django.db import migrations, models


# GHE-13 T-37 (DEV-746): the newest partner source version a workflow has used. Existing
# workflows have none (0), so partner messages without a version keep working for them.
class Migration(migrations.Migration):

    dependencies = [
        ('orchestration', '0006_escalation_raised'),
    ]

    operations = [
        migrations.AddField(
            model_name='workflowinstance', name='source_version',
            field=models.PositiveIntegerField(default=0)),
    ]
