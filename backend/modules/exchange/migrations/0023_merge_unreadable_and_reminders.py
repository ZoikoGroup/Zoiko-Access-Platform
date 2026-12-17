"""Joins venky's 0022 (a result flag for an unreadable value, DEV-622) and main's 0022 (one
critical-result reminder column) after merging main into venky (15 December 2026). No operations."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("exchange", "0022_merge_critical_reminders"),
        ("exchange", "0022_result_flag_unreadable"),
    ]

    operations = []
