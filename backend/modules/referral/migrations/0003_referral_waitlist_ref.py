from django.db import migrations, models


# DEV-750: the waiting-list entry an accepted referral created at the receiving clinic.
class Migration(migrations.Migration):

    dependencies = [
        ('referral', '0002_inbox_and_receiving'),
    ]

    operations = [
        migrations.AddField(
            model_name='referral', name='waitlist_ref',
            field=models.CharField(blank=True, db_default='', default='', max_length=22)),
    ]
