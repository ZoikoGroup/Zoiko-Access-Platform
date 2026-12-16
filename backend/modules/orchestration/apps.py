from django.apps import AppConfig


class OrchestrationConfig(AppConfig):
    """D05 kernel (GHE-12): workflow definitions, instances, evidence-gated transitions, timers.

    Separate from `modules.workflow` (the staff work queue), which it does not touch."""

    name = "modules.orchestration"
    label = "orchestration"

    def ready(self) -> None:
        # The worker checks for timers that ran out every 30 seconds.
        from foundation import periodic

        from .engine import adopt_all_tenants, fire_all_tenants, hand_over_all_tenants

        periodic.register("orchestration.timers", 30.0, fire_all_tenants)

        # GHE-12 WF-T42 (DEV-618): a journey whose owner can no longer act moves to a deputy.
        periodic.register("orchestration.owners", 300.0, adopt_all_tenants)

        # GHE-13 T-62 (DEV-609): journeys a switched-off market has stopped go to their owner.
        periodic.register("orchestration.market_off", 60.0, hand_over_all_tenants)

        # GHE-08 AT21 (DEV-486): escalations nobody has taken raise a platform incident.
        from . import unresolved

        periodic.register("orchestration.unresolved_escalations",
                          float(unresolved.CHECK_EVERY_SECONDS), unresolved.check)

        # GHE-12 WF-T33 (DEV-497): a workflow whose stored history fails raises an incident.
        from . import integrity

        periodic.register("orchestration.integrity", float(integrity.CHECK_EVERY_SECONDS),
                          integrity.check)

        # Referrals arriving and people joining a waiting list start the clinic's journey (DEV-395).
        from .subscribers import register_subscribers

        register_subscribers()
