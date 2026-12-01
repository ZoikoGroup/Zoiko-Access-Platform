from django.apps import AppConfig


class ConsentConfig(AppConfig):
    """A patient's choices about who may see what: purpose by purpose, with an end date if they want
    one, and a history that cannot be changed."""

    name = "modules.consent"
    label = "consent"

    def ready(self) -> None:
        # A patient-record merge (DEV-365): these rows stay with the record they were made for.
        from foundation import person_refs as _person_refs

        from .models import ConsentGrant as _Kept

        _person_refs.keep("consent.ConsentGrant", _Kept)
