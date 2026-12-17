"""GHE-06 AT-17 (DEV-666): a guardian's queued email or push names the access it rests on, so
ending or suspending that access withdraws what is still waiting. Adds only: blank columns with a
default, and two partial indexes over the few rows that carry one."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("foundation", "0015_slo_invalid_results"),
    ]

    operations = [
        migrations.AddField(
            model_name="queuedemail",
            name="grant_ref",
            field=models.CharField(blank=True, default="", max_length=22),
        ),
        migrations.AddField(
            model_name="queuedpush",
            name="grant_ref",
            field=models.CharField(blank=True, default="", max_length=22),
        ),
        migrations.AddIndex(
            model_name="queuedemail",
            index=models.Index(condition=~models.Q(grant_ref=""), fields=["grant_ref"],
                               name="mail_grant_idx"),
        ),
        migrations.AddIndex(
            model_name="queuedpush",
            index=models.Index(condition=~models.Q(grant_ref=""), fields=["grant_ref"],
                               name="push_grant_idx"),
        ),
    ]
