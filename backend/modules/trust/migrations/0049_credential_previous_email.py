from django.db import migrations, models


class Migration(migrations.Migration):
    """Keeps the address an email change replaced, for a week, so its owner can undo the change
    (DEV-647). Only adds columns and widens a list of choices."""

    dependencies = [("trust", "0048_organization_quiet_hours")]

    operations = [
        migrations.AddField(
            model_name="credential", name="previous_email",
            field=models.CharField(blank=True, default="", max_length=254)),
        migrations.AddField(
            model_name="credential", name="previous_email_until",
            field=models.DateTimeField(blank=True, null=True)),
        migrations.AlterField(
            model_name="authtoken", name="purpose",
            field=models.CharField(choices=[
                ("verify_email", "Verify email"), ("reset_password", "Reset password"),
                ("undo_email", "Undo an email change")], max_length=16)),
    ]
