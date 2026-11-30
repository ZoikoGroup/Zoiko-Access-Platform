from django.apps import AppConfig


class MedicationConfig(AppConfig):
    """Prescriptions recorded by a doctor and sent to a pharmacy partner (DEV-385)."""

    name = "modules.medication"
    label = "medication"
