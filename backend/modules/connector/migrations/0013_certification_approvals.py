from django.db import migrations, models


# GHE-13 T-47 (DEV-744): the signed approval of each certification step. A certification that went
# live before this has none, so it counts as not live until it is certified and put live again.
class Migration(migrations.Migration):

    dependencies = [
        ('connector', '0012_contract_speed_terms'),
    ]

    operations = [
        migrations.AddField(
            model_name='connectorcertification', name='approvals',
            field=models.JSONField(blank=True, default=list)),
    ]
