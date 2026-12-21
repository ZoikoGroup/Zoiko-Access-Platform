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
    assert "partner_target" in state["reference"] and "DEV-710" in state["reference"]


# ------------------------------------------------------------------ journeys, not uptime (E-04)
def test_the_agreed_definition_measures_whole_journeys():
    definition = sli_definition.current()
    assert sli_definition.shape_problems(definition) == []
    assert set(definition["journeys"]) == {"find_care", "sign_in"}
    assert definition == sli_definition.pinned()["definition"]


@pytest.mark.parametrize(("journeys", "problem"), [
    ({}, "measures only uptime is refused"),
    ({"up": {"steps": ["readiness"], "alert_after_failed_runs": 2}}, "measures only uptime"),
    ({"x": {"steps": ["pod_alive"], "alert_after_failed_runs": 2}}, "never takes: pod_alive"),
    ({"x": {"steps": [], "alert_after_failed_runs": 2}}, "has no steps"),
    ({"x": {"steps": ["clinics"], "alert_after_failed_runs": 0}}, "no failed-run threshold"),
])
def test_an_uptime_only_or_broken_definition_is_refused(journeys, problem):
    definition = dict(sli_definition.current(), journeys=journeys)
    assert any(problem in p for p in sli_definition.shape_problems(definition))


def test_an_uptime_only_definition_holds_releases_even_when_pinned(monkeypatch):
    monkeypatch.setattr(sli_definition, "JOURNEYS", {"up": ["readiness"]})
    agreed = dict(sli_definition.pinned(), definition=sli_definition.current())
    monkeypatch.setattr(sli_definition, "pinned", lambda: agreed)   # the JSON changed to match
    assert sli_definition.differences() == []
    state = _sli_definition_state()
    assert state["status"] == "missing" and "measures only uptime" in state["reference"]
