"""Public interface of the comms module (D05).

This is the ONLY module other domain modules may import from `modules.comms`.
Everything else (models, services, domain rules) is private. Enforced by import-linter.
"""

from . import alert_phone, push
from .breaker_alerts import check_text_breaker_alert, send_texts_and_alert
from .contact_problems import check_report, list_contact_problems, report_contact_problem
from .exchange_alerts import (
    alert_critical_result,
    open_urgent_failures,
    resolve_urgent_failure,
    send_escalation_alerts,
)
from .phone import confirm_code, phone_verified, send_code
from .report_email import send_weekly_reports
from .services import (
    email_notices_enabled,
    get_notification,
    list_for_persons,
    mark_read,
    quiet_hours_of,
    set_email_notices,
    set_quiet_hours,
    set_texts,
    set_weekly_report,
    texts_enabled,
    unread_count,
    weekly_report_enabled,
)
from .subscribers import register_subscribers

__all__ = [
    "push",
    "alert_phone",
    "alert_critical_result",
    "check_report", "list_contact_problems", "report_contact_problem",   # TC15, TC46
    "check_text_breaker_alert", "send_texts_and_alert",                  # DEV-434, TC42
    "open_urgent_failures",
    "resolve_urgent_failure",
    "confirm_code",
    "email_notices_enabled",
    "get_notification",
    "list_for_persons",
    "mark_read",
    "phone_verified",
    "quiet_hours_of",
    "register_subscribers",
    "send_code",
    "send_escalation_alerts",
    "send_weekly_reports", "set_weekly_report", "weekly_report_enabled",   # DEV-392
    "set_email_notices",
    "set_quiet_hours",
    "set_texts",
    "set_weekly_report",
    "texts_enabled",
    "unread_count",
    "weekly_report_enabled",
]
