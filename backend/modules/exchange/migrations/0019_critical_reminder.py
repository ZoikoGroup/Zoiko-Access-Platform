"""venky's T-59 column (DEV-853). main's 0018_critical_reminded (DEV-598) adds the same column, so
the database step adds it only if it is missing; this migration alone declares the field."""
from django.db import migrations, models

ADD = ("ALTER TABLE exchange_exchangerequest "
       "ADD COLUMN IF NOT EXISTS critical_reminded_at timestamp with time zone NULL")
DROP = "ALTER TABLE exchange_exchangerequest DROP COLUMN IF EXISTS critical_reminded_at"


class Migration(migrations.Migration):
    dependencies = [("exchange", "0018_result_provenance")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(ADD, reverse_sql=DROP)],
            state_operations=[
                migrations.AddField(
                    model_name="exchangerequest",
                    name="critical_reminded_at",
                    field=models.DateTimeField(blank=True, null=True),
                ),
            ],
        ),
    ]
