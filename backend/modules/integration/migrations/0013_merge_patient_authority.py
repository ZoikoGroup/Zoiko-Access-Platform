"""Joins this line's 0010 (who issues a system's patient numbers) with the partner-notice, key-expiry and sub-processor line ending at 0012. They touch different columns."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("integration", "0010_partnerclient_patient_id_authority"),
        ("integration", "0012_merge_quarantine_superseded"),
    ]

    operations = []
