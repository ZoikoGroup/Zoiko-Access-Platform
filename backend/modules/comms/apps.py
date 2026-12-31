from django.apps import AppConfig


class CommsConfig(AppConfig):
    """D16: Messaging and collaboration: intents, messages, delivery attempts and receipts."""

    name = "modules.comms"
    label = "comms"

    def ready(self) -> None:
        # The worker delivers booking events to this module's notifier.
        from .subscribers import register_subscribers

        register_subscribers()

        # In-app notices in the retention report and approved batches (TC54, DEV-437).
        from foundation import retention

        from .retention import count_older, erase_older

        retention.register("notifications", "In-app notices", "when it was sent", count_older,
                           erase=erase_older, suggested_days=2 * retention.YEAR)

        # Once an hour the worker checks for late work and emails clinic operations (once a day).
        from foundation import periodic

        from .digest import DIGEST_EVERY_SECONDS, send_late_digests

        periodic.register("comms.late_digest", DIGEST_EVERY_SECONDS, send_late_digests)

        # A patient-record merge moves this module's rows from one patient to the other.
        from foundation import person_refs

        from .models import ContactProblem, Notification

        person_refs.register("comms.Notification", Notification)
        # A report that a contact reached the wrong person is evidence: append-only, never moved
        # by a merge (only counted), like the ledger (DEV-428).
        person_refs.keep("comms.ContactProblem", ContactProblem)
        # TC39 (DEV-449): a follow-up moves with the patient; their contact needs stay on each
        # record (one row a patient), and a reviewer sees them counted.
        from .models import ContactFallback, ContactNeeds

        person_refs.register("comms.ContactFallback", ContactFallback)
        person_refs.keep("comms.ContactNeeds", ContactNeeds)
        # Held partner requests that wait too long are emailed to the administrator (DEV-310).
        from .exchange_alerts import ESCALATION_EVERY_SECONDS, send_escalation_alerts

        periodic.register("comms.escalations", ESCALATION_EVERY_SECONDS, send_escalation_alerts)

        # Hourly: a clinic that asked for it gets its weekly summary once each week (DEV-392).
        from .report_email import REPORT_EVERY_SECONDS, send_weekly_reports

        periodic.register("comms.weekly_report", REPORT_EVERY_SECONDS, send_weekly_reports)

        # Every 30 seconds the worker sends text messages that are due (DEV-194) and alerts the
        # platform incident log if the provider breaker opens (DEV-434, TC42).
        from .breaker_alerts import (
            check_email_breaker_alert,
            check_push_breaker_alert,
            send_texts_and_alert,
        )

        periodic.register("comms.texts", 30.0, lambda: send_texts_and_alert())
        periodic.register(
            "comms.email_alert", 30.0, lambda: int(check_email_breaker_alert() is not None))
        periodic.register(
            "comms.push_alert", 30.0, lambda: int(check_push_breaker_alert() is not None))

        # Every 30 seconds: push notifications that are due, then end devices that are gone (A11).
        from .push import send_and_tidy

        periodic.register("comms.push", 30.0, send_and_tidy)

        # Every minute: a critical alert whose only route was an email that failed or bounced
        # opens on the Dashboard; one the mail server took is closed (TC62, DEV-458).
        from .exchange_alerts import settle_all_tenants

        periodic.register("comms.urgent_email_watch", 60.0, settle_all_tenants)

        # A patient-record merge (DEV-365): these rows move to the surviving record.
        from foundation import person_refs

        from .models import Notification

        person_refs.register("comms.Notification", Notification)
