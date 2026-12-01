from django.apps import AppConfig


class CrossmatchConfig(AppConfig):
    """Matching a patient between separate customers, by fingerprint only (DEV-363)."""

    name = "modules.crossmatch"
    label = "crossmatch"

    def ready(self) -> None:
        # A patient-record merge (DEV-365): these rows stay with the record they were made for.
        from foundation import person_refs as _person_refs

        from .models import SharedKey as _Kept

        _person_refs.keep("crossmatch.SharedKey", _Kept)
