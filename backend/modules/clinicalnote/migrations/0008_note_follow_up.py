from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('clinicalnote', '0007_note_vitals'),
    ]

    operations = [
        migrations.AddField(
            model_name='clinicalnote',
            name='follow_up_enc',
            field=models.TextField(blank=True, default=''),
        ),
    ]
