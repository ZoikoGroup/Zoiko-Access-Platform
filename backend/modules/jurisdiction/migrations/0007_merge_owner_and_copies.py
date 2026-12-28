from django.db import migrations


class Migration(migrations.Migration):
    """Joins the pack-owner branch (DEV-733) and the signed-copy merge from the venky branch."""

    dependencies = [
        ('jurisdiction', '0006_merge_pack_copies'),
        ('jurisdiction', '0006_packowner'),
    ]

    operations = []
