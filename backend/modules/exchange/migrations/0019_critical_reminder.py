from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("exchange", "0018_result_provenance")]

    operations = [
        migrations.AddField(
            model_name="exchangerequest",
            name="critical_reminded_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
