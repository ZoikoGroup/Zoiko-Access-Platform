from django.db import migrations


class Migration(migrations.Migration):
    """Joins the clinic quiet-hours column (0048, DEV-642) with main's later trust migrations."""

    dependencies = [
        ("trust", "0048_organization_quiet_hours"),
        ("trust", "0059_merge_main"),
    ]

    operations = []
