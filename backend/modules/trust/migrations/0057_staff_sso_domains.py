"""GHE-06 AT-06 (DEV-674): the domains a customer's staff organization sign-ins must come from.
Adds only."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("trust", "0056_records_need_identity"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="staff_sso_domains",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
