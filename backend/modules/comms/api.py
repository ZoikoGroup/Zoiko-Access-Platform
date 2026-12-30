"""Public interface of the comms module (D05).

This is the ONLY module other domain modules may import from `modules.comms`.
Everything else (models, services, domain rules) is private. Enforced by import-linter.
"""

from . import alert_phone, push
from .breaker_alerts import (
    check_email_breaker_alert,
    check_push_breaker_alert,
    check_text_breaker_alert,
    send_texts_and_alert,
)
from .clinic_notices import NOTICES as CLINIC_NOTICES
from .clinic_notices import check as check_clinic_notice
from .clinic_notices import list_batches as list_notice_batches
from .clinic_notices import recall_batch as recall_notice_batch
from .clinic_notices import send_clinic_notice, stop_marketing
from .contact_needs import NEEDS as CONTACT_NEEDS
from .contact_needs import OUTCOMES as CONTACT_OUTCOMES
from .contact_needs import WAYS as CONTACT_WAYS
from .contact_needs import (
    get_fallback,
    interpreters_for,
    needs_of,
    record_contact,
    set_needs,
    with_needs,
)
from .contact_problems import check_report, list_contact_problems, report_contact_problem
from .exchange_alerts import (
    alert_critical_escalation,
    alert_critical_result,
    alert_duty_doctors,
    open_urgent_failures,
    resolve_urgent_failure,
    send_escalation_alerts,
)
from .letters import make_letter as make_contact_letter
from .market import emails_allowed
from .phone import confirm_code, phone_verified, send_code
from .report_email import send_weekly_reports
from .restoration import tell_service_restored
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
    "tell_service_restored",                                             # G-10, DEV-628
    "emails_allowed",                                                     # TC01
    "alert_phone",
    "alert_critical_escalation", "alert_critical_result", "alert_duty_doctors",
    "check_report", "list_contact_problems", "report_contact_problem",   # TC15, TC46
    "CONTACT_NEEDS", "CONTACT_OUTCOMES", "CONTACT_WAYS", "get_fallback", "needs_of",
    "record_contact", "set_needs", "with_needs",                 # TC39, DEV-449, DEV-617
    "interpreters_for", "make_contact_letter",                   # TC39, DEV-620
    "CLINIC_NOTICES", "check_clinic_notice", "send_clinic_notice",      # TC16
    "list_notice_batches", "recall_notice_batch",                         # TC24
    "stop_marketing",                                                     # TC51
    "check_text_breaker_alert", "send_texts_and_alert",                  # DEV-434, TC42
    "check_email_breaker_alert",                                         # AT26 (DEV-779)
    "check_push_breaker_alert",                                          # AT26 (DEV-780)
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
