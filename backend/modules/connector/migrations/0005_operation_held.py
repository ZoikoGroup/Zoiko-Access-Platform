from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("connector", "0004_certification_application")]

    operations = [
        migrations.AddField(
            model_name="externaloperation",
            name="held_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="operationevent",
            name="event_type",
            field=models.CharField(
                choices=[
                    ("requested", "Requested"),
                    ("sent", "Sent to the partner"),
                    ("accepted", "Receipt acknowledged"),
                    ("confirmed", "Confirmed by the partner"),
                    ("rejected", "Refused by the partner"),
                    ("unknown", "Outcome unknown"),
                    ("retry", "Will try again"),
                    ("dead", "Gave up"),
                    ("redriven", "Put back in the queue by a person"),
                    ("resolved", "Settled by a person"),
                    ("held", "Held: the partner was switched off"),
                ],
                max_length=10,
            ),
        ),
    ]
