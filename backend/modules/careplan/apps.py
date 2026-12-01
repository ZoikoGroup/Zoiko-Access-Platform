from django.apps import AppConfig


class CareplanConfig(AppConfig):
    """Care plans: goals a doctor sets and tasks someone owns (DEV-386)."""

    name = "modules.careplan"
    label = "careplan"

    def ready(self) -> None:
        # A patient-record merge (DEV-365): these rows stay with the record they were made for.
        from foundation import person_refs as _person_refs

        from .models import CarePlan as _Kept

        _person_refs.keep("careplan.CarePlan", _Kept)
