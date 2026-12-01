from django.apps import AppConfig


class EvidenceConfig(AppConfig):
    """D17: Analytics and evidence: audit events, disclosure log, evidence records, provenance."""

    name = "modules.evidence"
    label = "evidence"

    def ready(self) -> None:
        # A patient-record merge (DEV-365): these rows stay with the record they were made for.
        from foundation import person_refs as _person_refs

        from .models import Disclosure as _Kept

        _person_refs.keep("evidence.Disclosure", _Kept)
        # Counted for the retention report (DEV-398, suggested 10 years); never removed here.
        from foundation import retention

        from .retention import count_older

        retention.register("audit_log", "The audit log", "when it happened", count_older,
                           suggested_days=10 * retention.YEAR)

        # Daily: every customer's whole audit chain, from the first event (DEV-414). Screens check
        # only what came after the last proven point.
        from foundation import periodic

        from .audit import full_check_all_tenants

        periodic.register("evidence.audit_full_check", 86400.0, full_check_all_tenants)
