"""TC64 (DEV-623): sign the audit checkpoint, and sign the ones already there."""
from django.db import connection, migrations, models


def sign_existing(apps, schema_editor):
    from foundation.crypto import seal

    tenants = apps.get_model("trust", "Tenant").objects.values_list("id", "cell_id")
    for tenant_id, cell_id in tenants:
        with connection.cursor() as cursor:
            # One customer at a time: row-level security shows only the one named here.
            cursor.execute("SELECT set_config('app.cell_id', %s, true), "
                           "set_config('app.tenant_id', %s, true)", [cell_id, str(tenant_id)])
            cursor.execute("SELECT verified_seq, verified_hash FROM evidence_auditcheckpoint "
                           "WHERE tenant_id = %s AND verified_seq > 0", [tenant_id])
            for seq, event_hash in cursor.fetchall():
                cursor.execute(
                    "UPDATE evidence_auditcheckpoint SET signature = %s WHERE tenant_id = %s",
                    [seal("audit", str(tenant_id), str(seq), event_hash), tenant_id])


class Migration(migrations.Migration):
    dependencies = [("evidence", "0005_audit_origin_source"),
                    ("trust", "0046_merge_on_call_and_followup")]
    operations = [
        migrations.AddField("auditcheckpoint", "signature",
                            models.CharField(blank=True, default="", max_length=100)),
        migrations.RunPython(sign_existing, migrations.RunPython.noop),
    ]
