from django.apps import AppConfig


def _synthetic_journey() -> int:
    from .synthetic import check

    return check()


class ReadinessConfig(AppConfig):
    """GHE-20: go-live readiness for a release in a country (recorded, never executed)."""

    name = "modules.readiness"
    label = "readiness"

    def ready(self) -> None:
        # Every five minutes: a pretend person walks the main journey (G-07, DEV-469).
        from foundation import periodic

        from .synthetic import CHECK_EVERY_SECONDS

        periodic.register("readiness.synthetic_journey", CHECK_EVERY_SECONDS, _synthetic_journey)
