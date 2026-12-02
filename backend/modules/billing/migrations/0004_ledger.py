from typing import Any

import django.db.models.deletion
import foundation.ids
import foundation.timeutil
from django.db import migrations, models

from foundation.rls import EnableRLS

# The ledger can never be changed or removed: corrections are new entries (DEV-572).
APPEND_ONLY_SQL = """
CREATE TRIGGER billing_ledgerentry_no_change BEFORE UPDATE OR DELETE ON billing_ledgerentry
    FOR EACH ROW EXECUTE FUNCTION billing_append_only();
CREATE TRIGGER billing_ledgerline_no_change BEFORE UPDATE OR DELETE ON billing_ledgerline
    FOR EACH ROW EXECUTE FUNCTION billing_append_only();
"""
APPEND_ONLY_UNDO = """
DROP TRIGGER billing_ledgerentry_no_change ON billing_ledgerentry;
DROP TRIGGER billing_ledgerline_no_change ON billing_ledgerline;
"""

_BASE: list[tuple[str, Any]] = [
    ("id", models.UUIDField(default=foundation.ids.new_internal_id, editable=False, primary_key=True,
                            serialize=False)),
    ("public_id", models.CharField(default=foundation.ids.new_public_id, editable=False,
                                   max_length=22, unique=True)),
    ("cell_id", models.CharField(editable=False, max_length=32)),
    ("tenant_id", models.UUIDField(editable=False)),
    ("entity_version", models.PositiveIntegerField(default=1)),
    ("created_at", models.DateTimeField(default=foundation.timeutil.utc_now, editable=False)),
    ("updated_at", models.DateTimeField(auto_now=True)),
]


class Migration(migrations.Migration):

    dependencies = [
        ("billing", "0003_longer_payment_ref"),
    ]

    operations = [
        migrations.CreateModel(
            name="LedgerEntry",
            fields=[*_BASE,
                    ("organization_ref", models.CharField(max_length=22)),
                    ("number", models.CharField(max_length=14)),
                    ("kind", models.CharField(max_length=16)),
                    ("invoice_ref", models.CharField(blank=True, default="", max_length=22)),
                    ("document_ref", models.CharField(max_length=128)),
                    ("currency", models.CharField(max_length=3)),
                    ("posted_at", models.DateTimeField()),
                    ("actor_ref", models.CharField(max_length=64))],
            options={
                "abstract": False,
                "indexes": [
                    models.Index(fields=["cell_id", "tenant_id"], name="billing_le_scope_idx"),
                    models.Index(fields=["organization_ref", "posted_at"], name="billing_le_org_idx"),
                    models.Index(fields=["invoice_ref"], name="billing_le_invoice_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("tenant_id", "kind", "document_ref"),
                                            name="billing_ledger_once_per_document"),
                    models.UniqueConstraint(fields=("tenant_id", "number"), name="billing_ledger_number"),
                ],
            },
        ),
        migrations.CreateModel(
            name="LedgerLine",
            fields=[*_BASE,
                    ("account", models.CharField(choices=[
                        ("receivable.patient", "Owed by patients"),
                        ("revenue.services", "Fees for services"),
                        ("revenue.adjustments", "Reduced by credit notes"),
                        ("cash.desk", "Payments taken by the clinic"),
                        ("cash.online", "Online payments (with the payment provider)"),
                        ("unapplied.payments", "Payments not matched to a bill")], max_length=24)),
                    ("person_ref", models.CharField(blank=True, default="", max_length=22)),
                    ("debit_minor", models.PositiveBigIntegerField(default=0)),
                    ("credit_minor", models.PositiveBigIntegerField(default=0)),
                    ("entry", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                related_name="lines", to="billing.ledgerentry"))],
            options={
                "abstract": False,
                "indexes": [
                    models.Index(fields=["cell_id", "tenant_id"], name="billing_ll_scope_idx"),
                    models.Index(fields=["account", "person_ref"], name="billing_ll_account_idx"),
                ],
            },
        ),
        EnableRLS("billing_ledgerentry"),
        EnableRLS("billing_ledgerline"),
        migrations.RunSQL(APPEND_ONLY_SQL, APPEND_ONLY_UNDO),
    ]
