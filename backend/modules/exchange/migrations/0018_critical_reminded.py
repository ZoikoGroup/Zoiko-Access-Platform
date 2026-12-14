from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('exchange', '0017_alter_exchangerequest_result_flag'),
    ]

    operations = [
        migrations.AddField(
            model_name='exchangerequest',
            name='critical_reminded_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
