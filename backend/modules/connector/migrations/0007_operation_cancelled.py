from django.db import migrations, models

STATES = [
    ("pending", "Queued"),
    ("sent", "Being sent"),
    ("accepted", "Received by the partner"),
    ("confirmed", "Confirmed by the partner"),
    ("rejected", "Refused by the partner"),
    ("unknown", "Outcome unknown"),
    ("dead", "Needs a person"),
    ("cancelled", "Cancelled before it was sent"),
]
STEPS = [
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
    ("cancelled", "Cancelled before it was sent"),
]


class Migration(migrations.Migration):
    dependencies = [("connector", "0006_settled_by_person")]

    operations = [
        migrations.AlterField(
            model_name="externaloperation",
            name="state",
            field=models.CharField(choices=STATES, default="pending", max_length=10),
        ),
        migrations.AlterField(
            model_name="operationevent",
            name="event_type",
            field=models.CharField(choices=STEPS, max_length=10),
        ),
    ]
