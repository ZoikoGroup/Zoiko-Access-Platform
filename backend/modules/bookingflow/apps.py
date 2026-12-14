from django.apps import AppConfig


class BookingflowConfig(AppConfig):
    """Joins scheduling and partner connectors: a booking can be confirmed by the clinic's own
    booking system. Owns no tables."""

    name = "modules.bookingflow"
    label = "bookingflow"

    def ready(self) -> None:
        # The worker delivers connector answers here, so a partner's answer reaches the booking.
        from modules.connector import api as connector

        from .flow import stop_rule
        from .subscribers import register_subscribers

        register_subscribers()
        connector.register_stop_rule(stop_rule)     # AT34: nothing queued for a closed market
