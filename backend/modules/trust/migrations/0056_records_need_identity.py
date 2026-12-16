"""GHE-06 AT-01 (DEV-671): a customer can require a checked identity before patients see their
clinical records. Adds only."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("trust", "0055_signup_pending"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="records_need_identity",
            field=models.BooleanField(default=False),
        ),
    ]
