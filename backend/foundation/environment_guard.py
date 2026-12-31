"""A sandbox address never receives a real server's data (GHE-18 F-10, DEV-762).

Partners hand out sandbox addresses (sandbox.partner.example, partner-staging.example.com ...)
that look like any other web address. If one is registered on a real server, real patients'
references would flow to a place that is not production, so a real server refuses to register,
approve or send to an address that names itself as a sandbox, staging, test or demo system.

"A real server" is the same test the release check uses: development switches (DEBUG, the
development sign-in) off. Only names are judged: the guard cannot know what an address really is,
so it is a backstop to the approval of an address by a person, never a replacement for it."""
from __future__ import annotations

import ipaddress
import re

from django.conf import settings

SANDBOX_LABELS = frozenset({
    "sandbox", "sandboxes", "sbx", "staging", "stage", "stg", "uat", "preprod", "pre-prod", "qa",
    "test", "testing", "demo", "dev", "development", "localhost", "mock", "simulator",
})
TEST_SUFFIXES = (".test", ".example", ".invalid", ".localhost", ".local", ".internal")
_PIECES = re.compile(r"[a-z0-9]+")


def real_server() -> bool:
    return not getattr(settings, "DEBUG", False) and not getattr(settings, "DEV_AUTH_STUB", False)


def sandbox_reason(host: str) -> str:
    """Why this address looks like a sandbox, or "" when it does not. Names a kind, not a value."""
    h = (host or "").strip().lower().rstrip(".")
    if not h:
        return ""
    try:
        ip = ipaddress.ip_address(h)
        if ip.is_loopback or ip.is_private or ip.is_link_local:
            return "a local or private address"
        return ""
    except ValueError:
        pass
    if h.endswith(TEST_SUFFIXES) or h in ("localhost",):
        return "a name that is reserved for testing"
    for label in h.split("."):
        if label in SANDBOX_LABELS:
            return f"a name that says '{label}'"
        if any(p in SANDBOX_LABELS for p in _PIECES.findall(label)):
            return "a name that says it is a test or sandbox system"
    return ""


def refuses(host: str) -> str:
    """The reason this real server must not use the address, or "" (also "" on a development
    server, where sandbox addresses are the point)."""
    return sandbox_reason(host) if real_server() else ""
