from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('safety', '0010_careoperator'),
    ]

    operations = [
        migrations.AddField(
            model_name='intendedpurpose',
            name='marketing_claim',
            field=models.CharField(blank=True, default='', max_length=300),
        ),
    ]
