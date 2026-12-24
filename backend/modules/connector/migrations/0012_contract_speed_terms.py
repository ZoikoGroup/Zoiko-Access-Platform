from django.db import migrations, models


# GHE-18 C-08 (DEV-887): the contract's speed terms, part of a certification's scope. Existing
# certifications have none, so their circuits keep the developer's numbers.
class Migration(migrations.Migration):

    dependencies = [
        ('connector', '0011_operation_withdrawn_and_cancelled'),
    ]

    operations = [
        migrations.AddField(
            model_name='connectorcertification', name='max_response_ms',
            field=models.PositiveIntegerField(blank=True, null=True)),
        migrations.AddField(
            model_name='connectorcertification', name='failures_to_open',
            field=models.PositiveSmallIntegerField(blank=True, null=True)),
    ]
