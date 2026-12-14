"""A replayed critical result never alerts twice (GHE-18 C-06): the same delivery again, the same
report under a new delivery id, and a retry after the first alert already went."""
# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
import pytest

from tests.test_exchange import SUMMARY, _fhir_partner, _report, accepted, give_email, mails, step
from tests.test_exchange import world as world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def test_the_same_report_under_a_new_delivery_id_alerts_once(world):
    from tests.test_fhir_api import send_fhir

    _, clinic, lab = world
    sender = _fhir_partner(world)
    give_email(clinic, clinic.desk, "desk@clinic.test")
    request_id = accepted(clinic, lab)
    raw = _report(request_id, flag="AA", text="Potassium 6.8 mmol/L.")
    assert send_fhir(sender, raw, "fhir-replay-0001").json()["quarantined"] is False
    for again in ("fhir-replay-0002", "fhir-replay-0003"):
        send_fhir(sender, raw, again)
    assert len(mails("critical_result")) == 1


def test_a_partner_resending_the_same_critical_result_many_times_alerts_once(world):
    _, clinic, lab = world
    give_email(clinic, clinic.desk, "desk@clinic.test")
    request_id = accepted(clinic, lab)
    deliver = dict(result_ref="RES-0077", summary=SUMMARY, flag="critical")
    for _ in range(4):
        assert step(lab, request_id, "deliver", **deliver).status_code == 200
    assert len(mails("critical_result")) == 1
