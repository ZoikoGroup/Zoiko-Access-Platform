"""A 200 carrying a wrong patient result counts as a failed request (GHE-20 E-02, DEV-464)."""
import pytest

from api import result_checks
from foundation import error_budget, sli
from foundation.models import SloMinute
from modules.exchange import api as exchange
from tests.test_exchange import _reviewed_with_values, body
from tests.test_exchange import dev_login as dev_login  # noqa: F401  (the fixture)
from tests.test_exchange import world as world  # noqa: F401  (the fixture)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture
def counting(settings):
    settings.ZOIKO_SLO_RECORDING = True
    SloMinute.objects.all().delete()


def minutes():
    rows = SloMinute.objects.all()
    return (sum(r.total for r in rows), sum(r.server_errors for r in rows),
            sum(r.invalid_results for r in rows))


def spoil(monkeypatch, **changes):
    real = exchange.patient_result_detail

    def wrong(**kw):
        got = real(**kw)
        got.update(changes)
        return got
    monkeypatch.setattr(exchange, "patient_result_detail", wrong)


def test_a_sound_result_counts_as_a_good_request(world, counting):
    _, clinic, lab = world
    request_id = _reviewed_with_values(clinic, lab, hours_ago=30)
    SloMinute.objects.all().delete()
    assert clinic.get(f"exchange/mine/{request_id}", subject="pat").status_code == 200
    assert minutes() == (1, 0, 0)


def test_a_200_with_versions_that_disagree_is_counted_failed(world, counting, monkeypatch):
    _, clinic, lab = world
    request_id = _reviewed_with_values(clinic, lab, hours_ago=30)
    spoil(monkeypatch, version=7)
    SloMinute.objects.all().delete()
    r = clinic.get(f"exchange/mine/{request_id}", subject="pat")
    assert r.status_code == 200                                     # still answered...
    assert minutes() == (1, 0, 1)                                   # ...but counted as failed
    budget = error_budget.summary()["budgets"]["availability"]
    assert budget["failures"] == 1


def test_values_sent_too_early_are_removed_and_counted(world, counting, monkeypatch):
    _, clinic, lab = world
    request_id = _reviewed_with_values(clinic, lab, hours_ago=2)    # not yet for the patient
    spoil(monkeypatch, values=[{"name": "Haemoglobin", "value": 1}])
    SloMinute.objects.all().delete()
    r = clinic.get(f"exchange/mine/{request_id}", subject="pat")
    assert r.status_code == 200 and body(r)["result"]["values"] is None
    assert minutes()[2] == 1


def test_another_persons_result_is_refused_and_counted(world, counting, monkeypatch):
    _, clinic, lab = world
    request_id = _reviewed_with_values(clinic, lab, hours_ago=30)
    spoil(monkeypatch, person="SomeoneElse0000000000")
    SloMinute.objects.all().delete()
    assert clinic.get(f"exchange/mine/{request_id}", subject="pat").status_code == 404
    assert minutes() == (1, 0, 1)


def test_the_checks_and_reason_codes():
    good = {"person": "P1", "version": 1, "versions": [{"version": 1, "current": True}],
            "values_ready": True, "values": [{"name": "x"}], "held": None}
    assert result_checks.problem(good, "P1") is None
    assert result_checks.problem({**good, "values": None}, "P1") == "values_missing"
    assert result_checks.problem({**good, "values": None, "held": "dispute"}, "P1") is None
    with pytest.raises(ValueError):
        sli.mark_invalid("Free text with a name in it")


def test_a_failed_5xx_marked_invalid_counts_once(counting):
    error_budget.count("x", 500, 0.1, invalid=True)
    error_budget.count("x", 200, 0.1, invalid=True)
    assert minutes() == (2, 1, 1)
