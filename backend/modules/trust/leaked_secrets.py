"""A secret that reached a log line is a security incident (GHE-20 B-05, DEV-625).

The log filter (foundation/log_redaction.py, DEV-186) replaces what looks like a secret with
`[redacted]` and counts it by kind. `report()` turns those counts into ONE open platform security
incident: while one with this title is open, later catches add nothing new, so a noisy line does
not bury the incident list. The details carry the kinds and how many, never the secret, the line,
the logger or the request. Whoever looks rotates what leaked and finds the line that logged it.
"""
from __future__ import annotations

from foundation import log_redaction

INCIDENT_TITLE = "A secret reached the logs and was redacted"
REPORT_EVERY_SECONDS = 60.0


def report(counts: dict[str, int]) -> None:
    # Loaded here: importing incidents while the apps load would load the policy engine too early.
    from .incidents import open_platform_incident

    kinds = ", ".join(f"{kind} {n}" for kind, n in sorted(counts.items()))
    open_platform_incident(
        title=INCIDENT_TITLE,
        details=(f"The log filter replaced {sum(counts.values())} secret(s) with [redacted] "
                 f"({kinds}). Nothing secret was written, but the code that logged it must be "
                 "found and the secret treated as exposed: rotate it if it is real."),
        safety_impact=False, security=True)


def flush() -> int:
    """The worker job: report what the worker's own logs caught (web requests report their own)."""
    return log_redaction.report_caught()
