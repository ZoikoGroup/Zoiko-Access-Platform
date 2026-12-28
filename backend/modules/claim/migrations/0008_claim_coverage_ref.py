from django.db import migrations, models


# DEV-749: the patient's policy a claim was made against. Claims made before it have none.
class Migration(migrations.Migration):

    dependencies = [
        ('claim', '0007_claim_invoice_ref'),
    ]

    operations = [
        migrations.AddField(
            model_name='claim',
            name='coverage_ref',
            field=models.CharField(blank=True, db_default='', default='', max_length=22),
        ),
    ]
