from django.db import migrations


class Migration(migrations.Migration):
    """Joins the sign-in code (DEV-896) and the clinic's urgent channels (DEV-730, maruthi branch)."""

    dependencies = [
        ('trust', '0061_auth_token_sign_in_code'),
        ('trust', '0061_organization_urgent_channels'),
    ]

    operations = []
