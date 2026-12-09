"""Joins the booking-system cancel task (0006_alter_workitem_kind) with the contact-another-way task (0006_contact_needs). The next migration brings the two task-kind lists together."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("workflow", "0006_alter_workitem_kind"),
        ("workflow", "0006_contact_needs"),
    ]

    operations = []
