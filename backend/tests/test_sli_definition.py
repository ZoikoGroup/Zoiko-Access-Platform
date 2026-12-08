"""How the service levels are measured is pinned, and a change shows (GHE-20 E-07, DEV-468)."""
import pytest

from foundation import metrics
from modules.integration import api as integration
from modules.readiness import sli_definition
from modules.readiness.services import _sli_definition_state


def test_the_service_levels_are_measured_exactly_as_agreed():
    """THE configuration test: if this fails, the definition changed. Agree the change, record it
    in REGISTER.md, then update modules/readiness/sli_definition.json."""
    assert sli_definition.differences() == []
    agreed = sli_definition.pinned()
    assert agreed["fingerprint"] == sli_definition.fingerprint(sli_definition.current())


def test_dropping_partner_delays_from_the_partner_measure_is_caught(monkeypatch):
    slo = integration.partner_slo
    monkeypatch.setattr(slo, "FAILING_STATES", (slo.DeliveryState.DEAD_LETTER,))
    assert sli_definition.differences() == ["partner_failures"]


@pytest.mark.parametrize(("name", "value", "key"), [
    ("EXCLUDED", ("healthz", "readyz", "metrics", "bookings"), "excluded_routes"),
    ("LATENCY_THRESHOLD", 2.0, "latency_threshold_seconds"),
])
def test_a_quieter_measure_of_the_platform_is_caught(monkeypatch, name, value, key):
    monkeypatch.setattr(metrics, name, value)
    assert sli_definition.differences() == [key]


def test_a_change_holds_releases_and_names_what_changed(settings):
    assert _sli_definition_state()["status"] == "signed"
    settings.PARTNER_DELIVERY_TARGET = 0.9
    state = _sli_definition_state()
    assert state["status"] == "missing" and state["gate"] == "G3"
    assert "partner_target" in state["reference"] and "DEV-468" in state["reference"]
