"""Joins main's 0018_critical_reminded to venky's history (merge of main, 14 December 2026)."""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("exchange", "0018_critical_reminded"),
        ("exchange", "0021_merge_main_and_venky"),
    ]

    operations = []
