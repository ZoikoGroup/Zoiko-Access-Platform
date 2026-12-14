from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("connector", "0005_operation_held")]

    operations = [
        migrations.AddField(
            model_name="externaloperation",
            name="resolution_note",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AddField(
            model_name="externaloperation",
            name="settled_from",
            field=models.CharField(blank=True, default="", max_length=10),
        ),
    ]
