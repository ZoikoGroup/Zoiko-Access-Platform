"""The worker's job that erases shared names once an agreement has run out (DEV-301)."""

from __future__ import annotations

from foundation.cell_context import tenant_transaction

from .services import erase_expired_identities, escalate_old_holds


def erase_expired_all() -> int:
    """Look in Zoiko's platform space, where the exchange lives, and erase what has expired."""
    from modules.trust import api as trust  # imported late: trust itself reaches the exchange

    platform = next(
        (t for t in trust.list_tenants() if t["type"] == "platform" and t["status"] == "active"),
        None,
    )
    if platform is None:
        return 0
    with tenant_transaction(trust.context_for(platform["public_id"])):
        return erase_expired_identities()


def escalate_holds_all() -> int:
    """Escalate requests that have been held too long (DEV-303)."""
    from modules.trust import api as trust

    platform = next(
        (t for t in trust.list_tenants() if t["type"] == "platform" and t["status"] == "active"),
        None,
    )
    if platform is None:
        return 0
    with tenant_transaction(trust.context_for(platform["public_id"])):
        return escalate_old_holds()



def scan_attachments_all() -> int:
    """Scan lab PDFs still waiting for the virus check (DEV-345), in the platform space."""
    from modules.trust import api as trust

    platform = next(
        (t for t in trust.list_tenants() if t["type"] == "platform" and t["status"] == "active"),
        None,
    )
    if platform is None:
        return 0
    with tenant_transaction(trust.context_for(platform["public_id"])):
        from .services import scan_pending_attachments

        return scan_pending_attachments()


def chase_critical_all() -> int:
    """Chase CRITICAL results still unreviewed after CRITICAL_REMIND_MINUTES (T-59, DEV-606): the
    ordering person is alerted again by our own email, text and push, in their clinic's space. A
    failed alert is logged by class only and never undoes the mark: staff still see it overdue."""
    import logging

    from modules.comms import api as comms
    from modules.trust import api as trust

    from .services import chase_unreviewed_critical

    platform = next(
        (t for t in trust.list_tenants() if t["type"] == "platform" and t["status"] == "active"),
        None,
    )
    if platform is None:
        return 0
    with tenant_transaction(trust.context_for(platform["public_id"])):
        chased = chase_unreviewed_critical()
    for item in chased:
        try:
            with tenant_transaction(trust.context_for(item["clinic"])):
                comms.alert_critical_result(item["orderer"], request_ref=item["request"],
                                            reminder=True)
        except Exception as exc:  # noqa: BLE001 - one clinic's failure never stops the others
            logging.getLogger("zoiko.alerts").warning(
                "critical reminder failed: %s", type(exc).__name__)
    return len(chased)


def escalate_critical_all() -> int:
    """The second chase (DEV-714): CRITICAL results still unreviewed CRITICAL_ESCALATE_MINUTES after
    the first chase go to the clinic's doctors on duty for that partner and its administrators. A
    failed alert is logged by class only and never undoes the mark."""
    import logging

    from modules.comms import api as comms
    from modules.trust import api as trust

    from .services import escalate_unreviewed_critical

    platform = next(
        (t for t in trust.list_tenants() if t["type"] == "platform" and t["status"] == "active"),
        None,
    )
    if platform is None:
        return 0
    with tenant_transaction(trust.context_for(platform["public_id"])):
        escalated = escalate_unreviewed_critical()
    for item in escalated:
        try:
            with tenant_transaction(trust.context_for(item["clinic"])):
                comms.alert_critical_escalation(item["orderer"], item["partner"],
                                                item["request"])
        except Exception as exc:  # noqa: BLE001 - one clinic's failure never stops the others
            logging.getLogger("zoiko.alerts").warning(
                "critical escalation failed: %s", type(exc).__name__)
    return len(escalated)
