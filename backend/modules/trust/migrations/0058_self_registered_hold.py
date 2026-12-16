"""GHE-06 AT-09 (DEV-676): a case opened by a self-registered record nobody checked holds only
that record. Adds only."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("trust", "0057_staff_sso_domains"),
    ]

    operations = [
        migrations.AddField(
            model_name="person",
            name="self_registered",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="matchcase",
            name="hold_only",
            field=models.CharField(blank=True, default="", max_length=1),
        ),
    ]
