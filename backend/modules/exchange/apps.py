from django.apps import AppConfig


class ExchangeConfig(AppConfig):
    """The status exchange between separate customers (references and status only)."""

    name = "modules.exchange"
    label = "exchange"

    def ready(self) -> None:
        # Once an hour the worker erases names whose agreement has run out.
        from foundation import periodic

        from .jobs import (
            chase_critical_all,
            erase_expired_all,
            escalate_critical_all,
            escalate_holds_all,
            scan_attachments_all,
        )

        periodic.register("exchange.erase_expired", 3600.0, erase_expired_all)
        periodic.register("exchange.escalate_holds", 3600.0, escalate_holds_all)
        periodic.register("exchange.scan_attachments", 60.0, scan_attachments_all)
        # An unreviewed critical result is chased (T-59, DEV-606); checked every 5 minutes.
        periodic.register("exchange.chase_critical", 300.0, chase_critical_all)
        # ... and if still unreviewed an hour later, to the duty doctors and admins (DEV-757).
        periodic.register("exchange.escalate_critical", 300.0, escalate_critical_all)

        # A patient-record merge (DEV-365): these rows never move, they are only counted.
        from foundation import person_refs

        from .models import ExchangeRequest

        person_refs.keep("exchange.ExchangeRequest", ExchangeRequest)
