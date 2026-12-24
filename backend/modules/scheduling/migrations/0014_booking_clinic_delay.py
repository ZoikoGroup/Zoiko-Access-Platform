# DEV-902: the doctor's "I'm running behind", kept on each of that day's appointments.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('scheduling', '0013_booking_checked_in'),
    ]

    operations = [
        migrations.AddField(
            model_name='booking',
            name='clinic_delay_minutes',
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='booking',
            name='clinic_delay_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
