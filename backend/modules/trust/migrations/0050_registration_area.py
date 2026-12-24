"""A registration may be limited to one area (DEV-877, GHE-18 AT-05)."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("trust", "0049_contract_end")]

    operations = [
        migrations.AddField(
            model_name="qualification",
            name="area",
            field=models.CharField(blank=True, default="", max_length=60),
        ),
    ]
