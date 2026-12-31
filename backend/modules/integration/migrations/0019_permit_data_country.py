from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('integration', '0018_webhook_partner_client')]
    operations = [
        migrations.AddField(
            model_name='egresspermit', name='data_country',
            field=models.CharField(blank=True, default='', max_length=2, db_default='')),
    ]
