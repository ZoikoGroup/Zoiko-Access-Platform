from .base import *  # noqa: F403

DEBUG = True
DEV_AUTH_STUB = True
# The development server starts a new thread for every request, so a kept-open database connection
# is never used again: with a kept age they piled up until PostgreSQL refused new ones ("sorry, too
# many clients already") and clicks failed, in browser robots on CI and on developers' machines.
# Close each connection with its request here; production keeps its own setting.
DATABASES["default"]["CONN_MAX_AGE"] = 0  # noqa: F405
# The pretend partner connector (modules/connector/simulator.py). Never set in production.
CONNECTOR_SIMULATOR = True
CONNECTOR_ALLOW_INSECURE = True
# The pretend payment provider (modules/billing/payments.py). Never set in production.
BILLING_PRETEND_PROVIDER = True
BILLING_PAYMENT_PROVIDER = env("BILLING_PAYMENT_PROVIDER", "pretend")  # noqa: F405
# Clinical notes are on in development (DEV-324); production keeps them off until the clinical
# safety review signs them off. Set ZOIKO_CLINICAL_NOTES=false to see the app with them off.
CLINICAL_NOTES_ENABLED = env("ZOIKO_CLINICAL_NOTES", "true").lower() == "true"  # noqa: F405
# Development stand-in for the virus scanner (DEV-345): finds only the EICAR test file.
ATTACHMENT_SCANNER = env("ATTACHMENT_SCANNER", "pretend")  # noqa: F405
# Demo and test customers have no signed country pack: allow, and log what would be refused
# (DEV-383). Tests that check refusals switch this to "enforce" themselves.
ZOIKO_PACK_GATING = env("ZOIKO_PACK_GATING", "report")  # noqa: F405
ZOIKO_DATA_COUNTRIES = env("ZOIKO_DATA_COUNTRIES", "*")  # noqa: F405  DEV-418: demo data
# Development webhook receivers are not approved by anyone: send, and log (DEV-384).
ZOIKO_EGRESS = env("ZOIKO_EGRESS", "report")  # noqa: F405
# Nobody has approved message wording on a development machine: send, and log (DEV-386).
ZOIKO_TEMPLATE_GATING = env("ZOIKO_TEMPLATE_GATING", "report")  # noqa: F405
# The browser robots make many requests quickly from one address: report, and log (DEV-387).
ZOIKO_RATE_LIMITING = env("ZOIKO_RATE_LIMITING", "report")  # noqa: F405
# Nobody approves report measures on a development machine: show, and log (DEV-389).
ZOIKO_MEASURE_GATING = env("ZOIKO_MEASURE_GATING", "report")  # noqa: F405
COVER_SIMULATOR = True
# Pointers to records in a clinic's own system (DEV-041) are on in development; production keeps
# them off. Set ZOIKO_CLINICAL_REFERENCES=false to see the apps with them off.
CLINICAL_REFERENCES_ENABLED = env("ZOIKO_CLINICAL_REFERENCES", "true").lower() == "true"  # noqa: F405

# The development server's file watcher looks at every source file once a second. Over Docker
# Desktop's Windows folder share one look takes about 1.2 s (about 4 ms a file), so the server
# never rested and requests slowed down (browser robots timed out locally). Look every
# ZOIKO_RELOAD_POLL seconds instead (default 4): a saved file reloads within about 5 seconds.
from django.utils import autoreload as _autoreload  # noqa: E402

_autoreload.StatReloader.SLEEP_TIME = max(1, int(env("ZOIKO_RELOAD_POLL", "4")))  # noqa: F405
ZOIKO_PARTNER_AUDIENCE = env("ZOIKO_PARTNER_AUDIENCE", "optional")  # noqa: F405  DEV-595

# Every published event value is checked against the catalogue's types (DEV-600).
ZOIKO_STRICT_EVENTS = True
