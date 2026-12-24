"""The one way telemetry leaves the cell refuses a whole batch that holds an identifier, an email,
a phone number, an NHS number, a secret or free text (GHE-18 A-03, GHE-13 T-50, GHE-16 TC52;
DEV-754). Mostly what must be REFUSED."""
import pytest
from django.test import Client

from foundation import log_redaction, metrics, telemetry_export
from foundation.telemetry_export import TelemetryRefused, check, export
from modules.trust import leaked_secrets

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
NOW = 1_800_000_000.0


@pytest.fixture(autouse=True)
def fresh():
    metrics.reset()
    telemetry_export.reset()
    log_redaction.reset()
    yield
    metrics.reset()
    telemetry_export.reset()


def one(**labels):
    return [{"name": "zoiko_x", "labels": labels, "value": 1}]


def test_plain_operational_labels_pass():
    batch = one(route="api/v1/people/<str:person_id>/coverage", **{"class": "2xx"}, le="0.005")
    assert export("metrics", batch) == batch
    assert check(one(region="eu-west-2", cell="DEV-01", outcome="ok")) == {}


@pytest.mark.parametrize("labels, kind", [
    ({"route": "api/v1/people/zXi1uHrRmbXr22kZUW3GpQ/coverage"}, telemetry_export.IDENTIFIER),
    ({"route": "api/v1/lookup/a.patient@example.org"}, telemetry_export.EMAIL),
    ({"route": "api/v1/call/+44 7700 900123"}, telemetry_export.PHONE),
    ({"route": "api/v1/nhs/943 476 5919"}, telemetry_export.NHS),
    ({"route": "api/v1/x/pcsec_abcdefghijklmnop"}, telemetry_export.SECRET),
    ({"outcome": "Your appointment with Dr Mehta is tomorrow at ten"}, telemetry_export.FREE_TEXT),
    ({"outcome": "x" * 90}, telemetry_export.FREE_TEXT),
    ({"person": "anything"}, telemetry_export.UNLISTED_LABEL),
])
def test_one_bad_label_refuses_the_whole_batch(labels, kind):
    batch = one(route="api/v1/fine", **{"class": "2xx"}) + one(**labels)
    with pytest.raises(TelemetryRefused) as caught:
        export("metrics", batch)
    assert kind in caught.value.kinds and "api/v1/fine" not in str(caught.value)


def test_a_span_attribute_holding_a_message_body_is_refused():
    """TC52: a notification body in a trace."""
    span = [{"name": "send", "labels": {"outcome": "Dear Asha, your result is back and is normal"},
             "value": 1}]
    with pytest.raises(TelemetryRefused):
        export("trace", span)


def test_a_malformed_record_is_refused_not_ignored():
    assert check([{"name": "x", "labels": "route=a"}]) == {telemetry_export.UNLISTED_LABEL: 1}
    assert check(["x"]) == {telemetry_export.UNLISTED_LABEL: 1}   # type: ignore[list-item]


def test_a_refusal_counts_kinds_only_never_the_value():
    with pytest.raises(TelemetryRefused):
        export("metrics", one(route="api/v1/lookup/a.patient@example.org"))
    assert telemetry_export.pending() == {telemetry_export.EMAIL: 1}
    assert "patient" not in str(telemetry_export.pending())


# ------------------------------------------------------------------ the real metrics
def test_the_real_numbers_still_export():  # noqa: E501
    metrics.record("api/v1/people/<str:person_id>", 200, 0.01, now=NOW)
    assert "zoiko_http_requests_total" in metrics.prometheus_text()


def test_a_label_with_an_identifier_withholds_the_metrics_text():
    metrics.record("api/v1/people/zXi1uHrRmbXr22kZUW3GpQ/coverage", 200, 0.01, now=NOW)
    with pytest.raises(TelemetryRefused):
        metrics.prometheus_text()


def test_the_metrics_endpoint_says_withheld_and_a_privacy_incident_opens_once(settings):
    from foundation.cell_context import tenant_transaction
    from modules.trust import api as trust
    from tests.test_platform import Platform

    zoiko = Platform()
    settings.METRICS_TOKEN = "t" * 32
    telemetry_export.set_reporter(leaked_secrets.report_telemetry)
    metrics.record("api/v1/people/zXi1uHrRmbXr22kZUW3GpQ/coverage", 200, 0.01, now=NOW)
    for _ in range(2):                                   # a second refusal adds no second incident
        r = Client().get("/metrics", HTTP_AUTHORIZATION="Bearer " + "t" * 32)
        assert r.status_code == 503 and b"zXi1" not in r.content
    with tenant_transaction(zoiko.ctx):
        open_ones = [i for i in trust.list_incidents()
                     if i["status"] == "open" and i["title"] == leaked_secrets.TELEMETRY_TITLE]
    assert len(open_ones) == 1
    assert "zXi1" not in open_ones[0]["details"] and "identifier" in open_ones[0]["details"]


def test_a_failed_report_is_kept_for_next_time():
    def broken(counts):
        raise RuntimeError("down")

    telemetry_export.set_reporter(broken)
    with pytest.raises(TelemetryRefused):
        export("metrics", one(route="api/v1/lookup/a.patient@example.org"))
    assert telemetry_export.report_refused() == 0
    assert telemetry_export.pending() == {telemetry_export.EMAIL: 1}
    telemetry_export.set_reporter(leaked_secrets.report_telemetry)
