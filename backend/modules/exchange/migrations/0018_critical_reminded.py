"""main's T-59 column (DEV-598). The same column also comes from venky's 0019_critical_reminder
(DEV-853), so each adds it only if it is missing, and only 0019 declares the field: a fresh
database, one that ran main and one that ran venky all end up with one column (merge, 14 Dec 2026)."""
from django.db import migrations

ADD = ("ALTER TABLE exchange_exchangerequest "
       "ADD COLUMN IF NOT EXISTS critical_reminded_at timestamp with time zone NULL")


class Migration(migrations.Migration):

    dependencies = [
        ('exchange', '0017_alter_exchangerequest_result_flag'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(ADD, reverse_sql=migrations.RunSQL.noop)],
            state_operations=[],
        ),
    ]
