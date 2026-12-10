from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('foundation', '0014_batch_ref'),
    ]

    operations = [
        migrations.AddField(
            model_name='slominute',
            name='invalid_results',
            field=models.PositiveIntegerField(default=0),
        ),
    ]
