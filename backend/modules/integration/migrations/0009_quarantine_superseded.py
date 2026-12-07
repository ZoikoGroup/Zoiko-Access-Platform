"""A held message can be closed because its order moved on (DEV-585). Choices only: no database
change."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("integration", "0008_client_scopes")]

    operations = [
        migrations.AlterField(
            model_name="fhirquarantine",
            name="state",
            field=models.CharField(choices=[
                ("held", "Held for staff review"),
                ("discarded", "Discarded by staff"),
                ("resend_requested", "Resend requested by staff"),
                ("released", "Taken in after a retry"),
                ("superseded", "Closed: its order has moved on"),
            ], default="held", max_length=20),
        ),
    ]
