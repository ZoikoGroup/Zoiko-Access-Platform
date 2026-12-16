"""AT-12 (DEV-626): what was added while two records were merged."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("trust", "0046_merge_on_call_and_followup")]
    operations = [
        migrations.AddField("personmerge", "added_since",
                            models.JSONField(blank=True, default=dict)),
        migrations.AddField("personmerge", "added_checked_by_ref",
                            models.CharField(blank=True, default="", max_length=64)),
        migrations.AddField("personmerge", "added_checked_at",
                            models.DateTimeField(blank=True, null=True)),
    ]
