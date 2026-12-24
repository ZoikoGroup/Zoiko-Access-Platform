from django.db import migrations, models


# GHE-18 C-04 (DEV-890): when an overdue step's owner was emailed, and who.
class Migration(migrations.Migration):

    dependencies = [
        ('orchestration', '0004_safety_plan'),
    ]

    operations = [
        migrations.AddField(
            model_name='escalation', name='alerted_at',
            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            model_name='escalation', name='alerted_ref',
            field=models.CharField(blank=True, default='', max_length=22)),
    ]
