from django.apps import AppConfig


class CareplanConfig(AppConfig):
    """Care plans: goals a doctor sets and tasks someone owns (DEV-386)."""

    name = "modules.careplan"
    label = "careplan"
