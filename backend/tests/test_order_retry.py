"""AT24 (DEV-622): a retried order to a laboratory makes no second order."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from tests.test_exchange import body, world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
KEY = "order-retry-0000000001"


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def order(clinic, lab, key=KEY, label="Full blood count"):
    return clinic.post("exchange/requests", {
        "partner": lab.tenant_public_id, "kind": "lab_order", "label": label,
        "token": "ORD-0001", "urgency": "routine", "patient": clinic.person},
        subject="ops", key=key)


def sent(clinic):
    return body(clinic.get("exchange/requests", subject="ops"))["requests"]


def test_sending_again_with_the_same_key_gives_the_first_order(world):  # noqa: F811
    _, clinic, lab = world
    def audited() -> int:
        with tenant_transaction(clinic.clinic.ctx):
            return AuditEvent.objects.filter(action="exchange.send").count()

    first = order(clinic, lab)
    after_first = audited()
    again = order(clinic, lab)
    assert first.status_code == 201 and again.status_code == 200, again.content
    assert again["Idempotent-Replayed"] == "true"
    assert body(again)["request"]["id"] == body(first)["request"]["id"]
    assert len(sent(clinic)) == 1
    assert audited() == after_first            # the retry recorded no second sending


def test_the_key_cannot_carry_a_different_order(world):  # noqa: F811
    _, clinic, lab = world
    assert order(clinic, lab).status_code == 201
    other = order(clinic, lab, label="Liver panel")
    assert other.status_code == 409, other.content
    assert len(sent(clinic)) == 1
    assert json.loads(other.content)


def test_a_refused_order_can_be_retried_with_the_same_key(world):  # noqa: F811
    _, clinic, lab = world
    assert order(clinic, lab, label="x" * 200).status_code in (400, 422)
    assert sent(clinic) == []
    assert order(clinic, lab).status_code == 201
