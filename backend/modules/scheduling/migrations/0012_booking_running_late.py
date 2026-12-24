"""'I'm running late' on a booking (DEV-895): two nullable columns, nothing dropped or renamed."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("scheduling", "0011_booking_follow_up_note"),
    ]

    operations = [
        migrations.AddField(
            model_name="booking",
            name="running_late_minutes",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="booking",
            name="running_late_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
