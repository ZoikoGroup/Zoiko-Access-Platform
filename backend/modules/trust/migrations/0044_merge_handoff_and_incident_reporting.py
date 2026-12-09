"""Joins the on-call rota and hand-off check (0040) with the incident reporting, partner reference and security flag line ending at 0043. They touch different columns."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("trust", "0040_incident_all_paged_at_incident_handoff_checked_at_and_more"),
        ("trust", "0043_incident_security"),
    ]

    operations = []
