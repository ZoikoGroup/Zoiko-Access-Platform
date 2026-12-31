from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('trust', '0061_organization_urgent_channels')]
    operations = [
        migrations.AddField(
            model_name='supportaccess', name='working_from',
            field=models.CharField(blank=True, default='', max_length=2, db_default='')),
    ]
