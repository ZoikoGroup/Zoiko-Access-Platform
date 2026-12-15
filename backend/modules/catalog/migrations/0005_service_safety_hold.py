from django.db import migrations, models


# GHE-18 C-10 (DEV-643): a listing suspended for safety needs Zoiko's clinical safety officer's
# clearance before it can be restarted. Existing services have no hold.
class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0004_location_position'),
    ]

    operations = [
        migrations.AddField(
            model_name='service', name='safety_hold_at',
            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            model_name='service', name='safety_hold_by_ref',
            field=models.CharField(blank=True, default='', max_length=22)),
        migrations.AddField(
            model_name='service', name='safety_hold_reason',
            field=models.CharField(blank=True, default='', max_length=200)),
        migrations.AddField(
            model_name='service', name='safety_cleared_at',
            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            model_name='service', name='safety_cleared_by_ref',
            field=models.CharField(blank=True, default='', max_length=22)),
        migrations.AddField(
            model_name='service', name='safety_clearance_note',
            field=models.CharField(blank=True, default='', max_length=300)),
    ]
