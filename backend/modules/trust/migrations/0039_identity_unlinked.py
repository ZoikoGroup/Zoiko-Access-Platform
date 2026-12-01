from django.db import migrations, models


class Migration(migrations.Migration):
    """An outside sign-in the person unlinked (maruthi; it was in the second-factor migration, which
    main's two-step sign-in replaced)."""

    dependencies = [
        ("trust", "0038_emergency_access"),
    ]

    operations = [
        migrations.AddField(
            model_name="externalidentity",
            name="unlinked_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
