from django.db import migrations, models


# Where a site is on a map, so patients can sort by the nearest one. Existing sites have none yet.
class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0003_service_listing_state'),
    ]

    operations = [
        migrations.AddField(
            model_name='location',
            name='latitude',
            field=models.DecimalField(blank=True, decimal_places=5, max_digits=8, null=True),
        ),
        migrations.AddField(
            model_name='location',
            name='longitude',
            field=models.DecimalField(blank=True, decimal_places=5, max_digits=8, null=True),
        ),
    ]
