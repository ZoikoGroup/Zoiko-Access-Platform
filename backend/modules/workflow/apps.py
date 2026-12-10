from django.apps import AppConfig


class WorkflowConfig(AppConfig):
    """D05: Workflow fabric: definitions, instances, transitions, tasks, timers, exceptions.

    Built so far: the staff work queue (work items opened and closed by events)."""

    name = "modules.workflow"
    label = "workflow"

    def ready(self) -> None:
        # A patient-record merge (DEV-365): these rows stay with the record they were made for.
        from foundation import person_refs as _person_refs

        from .models import Handoff as _Kept

        _person_refs.keep("workflow.Handoff", _Kept)
        # The worker delivers booking, referral and message events to the work queue.
        from .subscribers import register_subscribers

        register_subscribers()

        # Every ten minutes the worker opens items for anything waiting that has none yet.
        from foundation import periodic

        from .jobs import SYNC_EVERY_SECONDS, sync_all_tenants

        periodic.register("workflow.sync", SYNC_EVERY_SECONDS, sync_all_tenants)

        # Handoffs nobody answered go to the fallback, then back to the sender (maruthi handoffs).
        from .handoffs import sweep_all_tenants

        periodic.register("workflow.handoffs", 300.0, sweep_all_tenants)

        # Nothing stays in the name of somebody who can no longer do it (DEV-588).
        from .departures import EVERY_SECONDS, release_all_tenants

        periodic.register("workflow.departures", EVERY_SECONDS, release_all_tenants)
