from django.apps import AppConfig


class CoverageConfig(AppConfig):
    """D12: Payer, entitlements and coverage: a patient's insurance policies."""

    name = "modules.coverage"
    label = "coverage"

    def ready(self) -> None:
        # A patient-record merge (DEV-365): these rows stay with the record they were made for.
        from foundation import person_refs as _person_refs

        from .models import CoverCheck as _Kept

        _person_refs.keep("coverage.CoverCheck", _Kept)
        # `manage.py rotate_field_keys` moves this module's encrypted values onto the current key.
        from foundation import rotation

        from .rotation import rotate

        rotation.register("coverage", rotate)

        # A patient-record merge (DEV-365): a policy moves, a sharing choice does not.
        from foundation import person_refs

        from .models import Coverage, InsuranceSharing

        person_refs.register("coverage.Coverage", Coverage)
        person_refs.keep("coverage.InsuranceSharing", InsuranceSharing)
