from django.apps import AppConfig


class SafetyConfig(AppConfig):
    """D08: clinical safety. The hazard register (docs schema file 05, `safety.hazard`)."""

    name = "modules.safety"
    label = "safety"

    def ready(self) -> None:
        # A patient-record merge (DEV-365): a condition flag FOLLOWS the patient, so a blocked
        # capability stays blocked after a merge (DEV-786). If both records carry the same flag,
        # the one that cannot move stays where it is and is reported.
        from foundation import person_refs

        from .models import PatientCondition

        person_refs.register("safety.PatientCondition", PatientCondition)
