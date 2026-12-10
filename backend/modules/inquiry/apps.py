from django.apps import AppConfig


class InquiryConfig(AppConfig):
    """Demo and partnership requests from the public website (URL path architecture v1.0:
    /institutional-team/inquiry, /become-partner/inquiry, /inquiry/receipt). DEV-451."""

    name = "modules.inquiry"
    label = "inquiry"

    def ready(self) -> None:
        # Daily: a request older than its keeping time is deleted (contact details are not kept
        # for longer than following up needs).
        from foundation import periodic

        from .services import PURGE_EVERY_SECONDS, purge_old

        periodic.register("inquiry.purge", PURGE_EVERY_SECONDS, purge_old)
