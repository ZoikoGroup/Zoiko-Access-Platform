"""When the filed result reached Zoiko, so an older held message is never applied over it
(DEV-585). One empty column; existing rows fall back to the time they were filed."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("exchange", "0015_held_closed")]

    operations = [
        migrations.AddField(
            model_name="exchangerequest",
            name="result_received_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
