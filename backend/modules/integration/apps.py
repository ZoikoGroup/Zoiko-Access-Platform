from django.apps import AppConfig


class IntegrationConfig(AppConfig):
    """GHE-13: outbound signed webhooks for partners and customers."""

    name = "modules.integration"
    label = "integration"

    def ready(self) -> None:
        from foundation import rotation

        from .rotation import rotate
        from .services import register_subscribers

        register_subscribers()
        rotation.register("integration", rotate)

        # Hourly: try again FHIR messages held over a code (DEV-338).
        from foundation import periodic

        from .jobs_retry import RETRY_EVERY_SECONDS, retry_all_tenants

        periodic.register("integration.fhir_retry", RETRY_EVERY_SECONDS, retry_all_tenants)

        # Daily: partner keys that will soon run out, or have, are told to the administrators.
        from .key_expiry import CHECK_EVERY_SECONDS, check_all_tenants

        periodic.register("integration.key_expiry", CHECK_EVERY_SECONDS, check_all_tenants)

        # Hourly: a partner address below its delivery target opens its own incident (G-09).
        from . import partner_slo

        periodic.register("integration.partner_slo", partner_slo.CHECK_EVERY_SECONDS,
                          partner_slo.check_all_tenants)

        # GHE-16 TC57 (DEV-450): a partner's notice to a patient is evidence of what was sent and
        # why: it stays on its record in a merge (counted for the reviewer), like a contact report.
        from foundation import person_refs

        from .models import ImagingEvidence, PartnerNotice

        person_refs.keep("integration.PartnerNotice", PartnerNotice)
        # GHE-13 T-28 (DEV-774): the identity of a scan a partner filed stays on its record in a
        # merge, counted for the reviewer, like a result.
        person_refs.keep("integration.ImagingEvidence", ImagingEvidence)
