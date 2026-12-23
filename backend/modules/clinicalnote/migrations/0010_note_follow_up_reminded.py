from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('clinicalnote', '0009_note_follow_up_closed'),
    ]

    operations = [
        migrations.AddField(
            model_name='clinicalnote',
            name='follow_up_reminded_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
