"""Joins main's 0009_quarantine_superseded with this branch's 0009 to 0011 (partner notices, key
expiry, sub-processors). Both lines start from 0008 and touch different tables."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("integration", "0009_quarantine_superseded"),
        ("integration", "0011_partner_subprocessors"),
    ]

    operations = []
