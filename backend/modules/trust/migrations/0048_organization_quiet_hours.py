"""GHE-16 TC30 (DEV-642): a clinic's own quiet hours for routine reminders."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("trust", "0047_merge_added_since")]
    operations = [
        migrations.AddField("organization", "quiet_hours", models.JSONField(blank=True, null=True)),
    ]
