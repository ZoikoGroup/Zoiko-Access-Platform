from django.db import migrations, models


# DEV-750: the accepted referral that put a patient on the waiting list.
class Migration(migrations.Migration):

    dependencies = [
        ('waitlist', '0004_rules_per_service'),
    ]

    operations = [
        migrations.AddField(
            model_name='waitentry', name='referral_ref',
            field=models.CharField(blank=True, db_default='', default='', max_length=22)),
    ]
