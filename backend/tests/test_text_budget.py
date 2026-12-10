"""DEV-480 (GHE-20 H-02): a monthly text budget never stops safety-critical texts. Over the budget
only routine texts (reminders, clinic news) are held back; everything else is still sent."""
import pytest

from foundation.cell_context import tenant_transaction
from foundation.models import QueuedText
from foundation.texts import OVER_BUDGET, queue_text, send_due_texts
from tests.test_clinician import Practice
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

NUMBER = "+447700900123"


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def queue(p, n, kind="booking_reminder", template="update"):
    with tenant_transaction(p.clinic.ctx):
        for _ in range(n):
            queue_text(kind=kind, to_number=NUMBER, template=template)


def urgent(p, n=1):
    queue(p, n, kind="result_urgent", template="urgent")


def working(number, body):
    return "SM1"


def held():
    return QueuedText.objects.filter(state="cancelled", last_error=OVER_BUDGET)


def test_over_the_budget_reminders_are_held_back_but_urgent_texts_still_go(settings):
    settings.TEXT_MONTHLY_CAP = 2
    p = Practice()
    queue(p, 2)
    assert send_due_texts(send=working) == 2                 # the budget is now used up
    queue(p, 2)
    urgent(p, 2)
    assert send_due_texts(send=working) == 2                 # the two urgent ones
    assert held().count() == 2
    assert all(t.body == "" and "7700" not in t.to_number for t in held())
    assert not QueuedText.objects.filter(kind="result_urgent").exclude(state="sent").exists()


def test_with_no_budget_nothing_is_held_back(settings):
    settings.TEXT_MONTHLY_CAP = 0
    p = Practice()
    queue(p, 5)
    assert send_due_texts(send=working) == 5
    assert not held().exists()


def test_held_reminders_never_stand_in_front_of_an_urgent_text(settings):
    settings.TEXT_MONTHLY_CAP = 1
    p = Practice()
    queue(p, 1)
    send_due_texts(send=working)
    queue(p, 20)                                             # a full batch of reminders first
    urgent(p)
    send_due_texts(send=working, limit=20)
    send_due_texts(send=working, limit=20)
    assert QueuedText.objects.get(kind="result_urgent").state == "sent"
    assert held().count() == 20


def test_support_gets_one_incident_with_counts_only(settings):
    from modules.comms import api as comms
    from modules.trust import api as trust

    settings.TEXT_MONTHLY_CAP = 1
    world = Platform()
    p = Practice()
    queue(p, 3)
    comms.send_texts_and_alert(send=working)
    comms.send_texts_and_alert(send=working)
    with tenant_transaction(world.ctx):
        rows = [i for i in trust.list_incidents()
                if i["status"] == "open" and i["title"] == "Monthly text budget reached"]
    assert len(rows) == 1
    details = rows[0]["details"]
    assert "2 routine texts" in details and "still sent over the budget" in details
    assert "+44" not in details and "7700" not in details
