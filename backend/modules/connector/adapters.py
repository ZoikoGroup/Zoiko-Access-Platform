"""What a partner adapter looks like, and the registry of the ones this cell may use.

An adapter translates between Zoiko's reference-only request and ONE partner's own protocol (FHIR,
HL7, X12, a private API). It knows how to send an operation and how to ask the partner what became
of it. It never touches the database: the connector service does that.

An adapter signals three different things, and they must not be confused:

  returns a PartnerResult      the partner answered (accepted, confirmed, rejected...)
  raises AdapterUnavailable    the call certainly did NOT reach the partner (connection refused):
                               sending it again is safe
  raises AdapterTimeout        the call went out and no answer came back: the partner MAY have done
                               it. Never blindly sent again; reconciliation asks the partner first
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol

from django.conf import settings


class Outcome(str, Enum):
    ACCEPTED = "accepted"        # the partner has it (a technical receipt, not a result)
    CONFIRMED = "confirmed"      # the partner says it is done
    REJECTED = "rejected"        # the partner says no
    PENDING = "pending"          # (a question's answer) still being worked on
    NOT_FOUND = "not_found"      # (a question's answer) the partner has no record of it


@dataclass(frozen=True)
class PartnerResult:
    outcome: Outcome
    partner_ref: str = ""        # the partner's own id for the operation
    code: str = ""               # a short reason code from the partner (never free text)


@dataclass(frozen=True)
class OperationView:
    """What an adapter is shown: references and flat request values only."""

    operation_ref: str
    operation_type: str
    subject_ref: str
    idempotency_key: str
    partner_ref: str
    request: dict[str, Any] = field(default_factory=dict)


class AdapterTimeout(Exception):
    """The call went out and no answer came back. The outcome is unknown."""


class AdapterUnavailable(Exception):
    """The call did not reach the partner. Safe to send again."""


class AdapterUnsupported(Exception):
    """The partner does not support what we sent (a profile, version or kind of operation). Waiting
    will not help: the connector is halted until a person resets it (DEV-221, T-32)."""


class Adapter(Protocol):
    key: str
    # True when the partner honours our idempotency key, so asking twice does the thing once.
    idempotent: bool
    # Optional: `profile_version` and `auth_method` (how it signs in; "hmac-sha256" when unsaid).
    # Changing either needs certifying again (certification.profile_of).
    # Optional: `cancels = True` when it accepts a "booking.cancel" (see can_cancel).

    def submit(self, operation: OperationView) -> PartnerResult: ...

    def query(self, operation: OperationView) -> PartnerResult: ...


_adapters: dict[str, Adapter] = {}


def register(adapter: Adapter) -> None:
    """Make an adapter available. Registering the same key again replaces it.

    A pretend partner (an adapter marked `simulated`) is refused unless this deployment's settings
    say CONNECTOR_SIMULATOR = True, which only the development and test settings do. Production
    never has it, so a clinic there can never be pointed at a partner that does not exist."""
    if getattr(adapter, "simulated", False) and not getattr(settings, "CONNECTOR_SIMULATOR", False):
        raise RuntimeError("the pretend partner is only for development and tests")
    _adapters[adapter.key] = adapter


def get(key: str) -> Adapter | None:
    return _adapters.get(key)


def can_cancel(key: str) -> bool:
    """Does the partner take a "booking.cancel"? Only one that says so (`cancels = True`) is sent
    one: anything else would halt the connector as unsupported (DEV-615)."""
    return bool(getattr(_adapters.get(key), "cancels", False))


def is_simulated(key: str) -> bool:
    """True for a pretend partner (development and tests only, synthetic data)."""
    found = _adapters.get(key)
    return bool(found is not None and getattr(found, "simulated", False))


def registered() -> list[str]:
    return sorted(_adapters)


def clear() -> None:
    """For tests only."""
    _adapters.clear()
