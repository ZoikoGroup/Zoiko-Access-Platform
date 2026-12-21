"""Demo data goes only to a local development backend (DEV-762, the lead's "drop mock data"
answer: guard the seed scripts rather than delete them).

Every seed script calls `local_only(...)` with the addresses it will write to, before it sends
anything. An address whose host is not this machine or the Docker Compose backend is refused, so a
mistyped or exported ZOIKO_API / ZOIKO_DEV_API can never put demo patients, logins or passwords
into a real system. (The backend refuses the dev console API itself outside development too.)
"""
from __future__ import annotations

import sys
from urllib.parse import urlparse

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "backend"})


def is_local(url: str) -> bool:
    return (urlparse(url).hostname or "") in LOCAL_HOSTS


def local_only(*urls: str) -> None:
    """Stop the script unless every address is a local development backend."""
    for url in urls:
        if not is_local(url):
            host = urlparse(url).hostname or url
            sys.exit(f"Refused: demo data goes only to a local development backend, not {host}.")
