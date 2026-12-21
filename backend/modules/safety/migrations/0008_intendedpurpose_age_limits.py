from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('safety', '0007_intendedpurpose_allowed_specialties'),
    ]

    operations = [
        migrations.AddField(
            model_name='intendedpurpose',
            name='min_age',
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='intendedpurpose',
            name='max_age',
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
    ]
