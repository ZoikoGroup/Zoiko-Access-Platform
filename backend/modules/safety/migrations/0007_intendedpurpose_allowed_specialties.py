from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('safety', '0006_intendedpurpose_allowed_roles'),
    ]

    operations = [
        migrations.AddField(
            model_name='intendedpurpose',
            name='allowed_specialties',
            field=models.JSONField(blank=True, default=list),
        ),
    ]
