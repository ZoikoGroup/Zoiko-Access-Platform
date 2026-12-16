"""GHE-06 AT-02 (DEV-668): an "undo this email change" link, sent to the old address, keeps the
address to put back (encrypted). Adds only."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("trust", "0053_incident_restoration"),
    ]

    operations = [
        migrations.AddField(
            model_name="authtoken",
            name="restore_enc",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AlterField(
            model_name="authtoken",
            name="purpose",
            field=models.CharField(
                choices=[("verify_email", "Verify email"), ("reset_password", "Reset password"),
                         ("undo_email", "Undo an email change")],
                max_length=16),
        ),
    ]
