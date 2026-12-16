# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""GHE-18 C-06 (DEV-638): a replayed critical result, or a replayed event, never alerts twice.

Two kinds of replay: the lab sends the same critical delivery again (its retry after a lost
answer), and the outbox hands the same event to its subscribers again (a relay that died before
marking it published). Each alert, text, push and duty-doctor email goes out once."""
from typing import Any

import pytest

from foundation import dispatch
from foundation.cell_context import tenant_transaction
from foundation.models import OutboxEvent, OutboxState
from foundation.outbox import relay_once
from modules.comms import exchange_alerts
from modules.comms.models import Notification
from modules.comms.subscribers import register_subscribers
from modules.exchange import api as exchange
from tests.test_clinical_duty import on_duty, protocol, staffed, told
from tests.test_exchange import accepted, correct, give_email, mails, step
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture


def _note(into: list[Any], item: Any, answer: Any) -> Any:
    """Note what was handed over, then answer as the real call would."""
    into.append(item)
    return answer

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def test_a_critical_delivery_sent_three_times_alerts_each_person_once(exchange_world,
                                                                      monkeypatch):
    clinic, lab = staffed(exchange_world)
    give_email(clinic, clinic.desk, "desk@clinic.test")
    on_duty(clinic)
    assert protocol(clinic, lab).status_code == 201
    pushes: list[Any] = []
    texts: list[Any] = []
    real_push, real_text = exchange_alerts.push_to_login, exchange_alerts.text_critical
    monkeypatch.setattr(exchange_alerts, "push_to_login",
                        lambda who, **kw: _note(pushes, who, real_push(who, **kw)))
    monkeypatch.setattr(exchange_alerts, "text_critical",
                        lambda who: _note(texts, who, real_text(who)))
    request_id = accepted(clinic, lab)
    deliver = dict(result_ref="RES-7", summary="K 6.9", flag="critical")
    for _ in range(3):                                   # the lab's retries
        assert step(lab, request_id, "deliver", **deliver).status_code == 200
    assert told("critical_result") == ["desk@clinic.test"]
    assert told("critical_result_duty") == ["duty@clinic.test"]
    assert len(texts) == 1                               # the orderer, once
    assert sorted(pushes) == sorted({*pushes}) and len(pushes) == 2   # orderer and duty, once


def test_a_changed_critical_result_is_a_new_alert_not_a_replay(exchange_world):
    _, clinic, lab = exchange_world
    give_email(clinic, clinic.desk, "desk@clinic.test")
    request_id = accepted(clinic, lab)
    assert step(lab, request_id, "deliver", result_ref="RES-8", summary="K 6.9",
                flag="critical").status_code == 200
    assert correct(lab, request_id, result_ref="RES-8", summary="K 7.4",
                   flag="critical").status_code == 200
    assert len(mails("critical_result")) == 2           # new information: told again


def test_a_replayed_event_tells_the_patient_once(exchange_world):
    _, clinic, _ = exchange_world
    register_subscribers()
    with tenant_transaction(clinic.clinic.ctx):
        exchange.announce_reviewed(request_ref="REQ-replay-1", person_ref=clinic.person,
                                   kind="lab")
    relay_once(dispatch.dispatch)
    with tenant_transaction(clinic.clinic.ctx):
        row = OutboxEvent.objects.get(aggregate_ref="REQ-replay-1")
        assert row.state == OutboxState.PUBLISHED
        # The relay died before it could mark the event published: it is handed out again.
        OutboxEvent.objects.filter(pk=row.pk).update(state=OutboxState.PENDING,
                                                     published_at=None)
    relay_once(dispatch.dispatch)
    relay_once(dispatch.dispatch)
    with tenant_transaction(clinic.clinic.ctx):
        told_ = Notification.objects.filter(person_ref=clinic.person, kind="exchange_reviewed")
        assert told_.count() == 1
        assert told_.get().source_event_id == row.event_id
