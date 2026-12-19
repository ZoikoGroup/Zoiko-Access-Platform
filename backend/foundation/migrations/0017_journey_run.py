from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('foundation', '0016_queue_grant_ref'),
    ]

    operations = [
        migrations.CreateModel(
            name='JourneyRun',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('at', models.DateTimeField(db_index=True)),
                ('ok', models.BooleanField()),
                ('failed_step', models.CharField(blank=True, default='', max_length=24)),
            ],
        ),
    ]
