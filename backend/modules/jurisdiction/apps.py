from django.apps import AppConfig


def _pack_expiry() -> int:
    from .expiry import check

    return check()


def _pack_drift() -> int:
    from .drift import check

    return check()


class JurisdictionConfig(AppConfig):
    """GHE-04: country capability packs (recorded and reviewed here; never made live here)."""

    name = "modules.jurisdiction"
    label = "jurisdiction"

    def ready(self) -> None:
        # Every 15 minutes: a signed pack whose signature no longer checks out (F-02, DEV-481).
        from foundation import periodic

        from .drift import CHECK_EVERY_SECONDS

        periodic.register("jurisdiction.pack_drift", CHECK_EVERY_SECONDS, _pack_drift)
        # A review date coming up or passed (AT-28, DEV-604).
        from .expiry import CHECK_EVERY_SECONDS as EXPIRY_EVERY_SECONDS

        periodic.register("jurisdiction.pack_expiry", EXPIRY_EVERY_SECONDS, _pack_expiry)
