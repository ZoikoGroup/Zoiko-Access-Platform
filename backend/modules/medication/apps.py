from django.apps import AppConfig


class MedicationConfig(AppConfig):
    """Prescriptions recorded by a doctor and sent to a pharmacy partner (DEV-385)."""

    name = "modules.medication"
    label = "medication"

    def ready(self) -> None:
        # A patient-record merge (DEV-365): these rows stay with the record they were made for.
        from foundation import person_refs as _person_refs

        from .models import Prescription as _Kept

        _person_refs.keep("medication.Prescription", _Kept)
