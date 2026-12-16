"""GHE-06 AT-28 (DEV-669): a patient's sign-up is finished from the link sent to the address.
Adds only."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("trust", "0054_undo_email_change"),
    ]

    operations = [
        migrations.AddField(
            model_name="credential",
            name="signup_pending",
            field=models.BooleanField(default=False),
        ),
    ]
