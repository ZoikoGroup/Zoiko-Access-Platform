"""A held result can be closed because its request moved on (DEV-584). Choices only: no database
change."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("exchange", "0014_withdrawn_fulfilment_held")]

    operations = [
        migrations.AlterField(
            model_name="heldresult",
            name="status",
            field=models.CharField(choices=[
                ("held", "Held: does not match"),
                ("proposed", "Release proposed, waiting for a second person"),
                ("released", "Released to the request"),
                ("rejected", "Sent back to the partner"),
                ("closed", "Closed: the request moved on"),
            ], default="held", max_length=10),
        ),
    ]
