from django.apps import AppConfig


class TrustConfig(AppConfig):
    """D01: Trust, parties and tenancy: orgs, actors, persons, roles, delegation."""

    name = "modules.trust"
    label = "trust"

    def ready(self) -> None:
        # A patient-record merge (DEV-365): these rows stay with the record they were made for.
        from foundation import person_refs as _person_refs

        from .models import EmergencyAccess as _Kept

        _person_refs.keep("trust.EmergencyAccess", _Kept)
        # Hourly: a patient whose identity check has expired stops showing as verified.
        from foundation import periodic

        from .identity_jobs import REFRESH_EVERY_SECONDS, refresh_all_tenants

        periodic.register("trust.identity_expiry", REFRESH_EVERY_SECONDS, refresh_all_tenants)
        # A few times a day: a child who has come of age stops a parent's access until they decide.
        from .age_jobs import REVIEW_EVERY_SECONDS, review_all_tenants

        periodic.register("trust.age_review", REVIEW_EVERY_SECONDS, review_all_tenants)
        # `manage.py rotate_field_keys` moves this module's encrypted values onto the current key.
        from foundation import rotation

        from .rotation import rotate

        rotation.register("trust", rotate)

        # Counted for the retention report (DEV-398, suggested 2 years); never closed here.
        from foundation import retention

        from .retention import count_older

        retention.register("unused_accounts", "Accounts nobody has signed in to",
                           "the last sign-in", count_older, suggested_days=2 * retention.YEAR)

        # Hourly: a patient whose identity check has expired stops showing as verified.
        from foundation import periodic

        from .identity_jobs import REFRESH_EVERY_SECONDS, refresh_all_tenants

        periodic.register("trust.identity_expiry", REFRESH_EVERY_SECONDS, refresh_all_tenants)

        # Every minute: a serious incident nobody acknowledged in time goes to its deputy (DEV-202).
        from .oncall import ESCALATE_EVERY_SECONDS, escalate_all

        periodic.register("trust.incident_escalation", ESCALATE_EVERY_SECONDS, escalate_all)

        # Every 15 minutes: an incident past its regulator's time limit is flagged (DEV-452).
        # Loaded when the job runs: importing it here would load the policy engine too early.
        def _report_deadlines() -> int:
            from .safety_reporting import flag_overdue_all

            return flag_overdue_all()

        periodic.register("trust.report_deadlines", 15 * 60, _report_deadlines)

        # A secret caught by the log filter opens a security incident (B-05, DEV-625).
        from foundation import log_redaction

        from . import leaked_secrets

        log_redaction.set_reporter(leaked_secrets.report)
        # An export the telemetry filter refused opens a privacy incident (A-03, DEV-754).
        from foundation import telemetry_export

        telemetry_export.set_reporter(leaked_secrets.report_telemetry)
        # A key service out past its grace period opens one incident (B-10, DEV-759).
        from foundation import key_outage

        key_outage.set_reporter(leaked_secrets.report_key_outage)
        periodic.register("trust.telemetry_refused", leaked_secrets.REPORT_EVERY_SECONDS,
                          leaked_secrets.flush_telemetry)
        periodic.register("trust.leaked_secrets", leaked_secrets.REPORT_EVERY_SECONDS,
                          leaked_secrets.flush)

        # Work refused for another cell is audited in this one (AT-22, DEV-635).
        from foundation import cell_context

        from . import cross_cell

        cell_context.set_refusal_reporter(cross_cell.report)
        periodic.register("trust.cross_cell_refused", cross_cell.REPORT_EVERY_SECONDS,
                          cross_cell.flush)
