"""A secret that reached a log line is a security incident (GHE-20 B-05, DEV-625).

The log filter (foundation/log_redaction.py, DEV-186) replaces what looks like a secret with
`[redacted]` and counts it by kind. `report()` turns those counts into ONE open platform security
incident: while one with this title is open, later catches add nothing new, so a noisy line does
not bury the incident list. The details carry the kinds and how many, never the secret, the line,
the logger or the request. Whoever looks rotates what leaked and finds the line that logged it.

Clinical payload caught the same way (GHE-20 E-05, DEV-819) is a privacy issue, not a secret: it
opens its own incident (PRIVACY_TITLE), again once while one is open, with kinds and counts only.
"""
from __future__ import annotations

from foundation import log_redaction

INCIDENT_TITLE = "A secret reached the logs and was redacted"
PRIVACY_TITLE = "Privacy: clinical or personal data reached the logs and was redacted"
REPORT_EVERY_SECONDS = 60.0


def report(counts: dict[str, int]) -> None:
    # Loaded here: importing incidents while the apps load would load the policy engine too early.
    from .incidents import open_platform_incident

    privacy = {k: n for k, n in counts.items() if k in log_redaction.PRIVACY_KINDS}
    secrets = {k: n for k, n in counts.items() if k not in log_redaction.PRIVACY_KINDS}
    if privacy:
        found = ", ".join(f"{kind} {n}" for kind, n in sorted(privacy.items()))
        open_platform_incident(
            title=PRIVACY_TITLE,
            details=(f"The log filter replaced {sum(privacy.values())} piece(s) of clinical or "
                     f"personal data with [redacted] ({found}). Nothing was written, but the code "
                     "that logged it must be found and fixed, and the privacy lead told."),
            safety_impact=False, security=False)
    if not secrets:
        return
    kinds = ", ".join(f"{kind} {n}" for kind, n in sorted(secrets.items()))
    open_platform_incident(
        title=INCIDENT_TITLE,
        details=(f"The log filter replaced {sum(secrets.values())} secret(s) with [redacted] "
                 f"({kinds}). Nothing secret was written, but the code that logged it must be "
                 "found and the secret treated as exposed: rotate it if it is real."),
        safety_impact=False, security=True)


def flush() -> int:
    """The worker job: report what the worker's own logs caught (web requests report their own)."""
    return log_redaction.report_caught()
