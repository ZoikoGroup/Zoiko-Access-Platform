from django.apps import AppConfig


class ClinicalrefConfig(AppConfig):
    """Pointers to clinical records kept in a clinic's OWN system (DEV-041, decision 3).
    Switched off unless CLINICAL_REFERENCES_ENABLED is True. No clinical content is ever stored."""

    name = "modules.clinicalref"
    label = "clinicalref"

    def ready(self) -> None:
        from foundation import retention

        # Past an approved period, a batch two administrators approve erases the pointer's id in
        # the clinic's system and tells each patient (DEV-369, on main's batches DEV-398).
        from .retention import count_older, erase_older

        retention.register("clinical_references", "Pointers to clinical records",
                           "the day the record is about", count_older, erase=erase_older,
                           suggested_days=8 * retention.YEAR)

        # A patient-record merge (DEV-365): these rows never move, they are only counted.
        from foundation import person_refs

        from .models import ClinicalReference

        person_refs.keep("clinicalref.ClinicalReference", ClinicalReference)
