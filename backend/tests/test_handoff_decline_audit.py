"""GHE-16 TC31 (DEV-635): a declined handoff is on the record, with who declined, which handoff and
where it went, and the reason the doctor gave is kept on the handoff, not lost."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence import api as evidence
from modules.trust import api as trust
from tests.test_batch9_batch10 import body
from tests.test_exchange import world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def test_a_decline_is_recorded_with_who_which_handoff_and_where_it_went(world):  # noqa: F811
    _, clinic, _ = world
    doc3 = clinic.login("doc3", trust.ActorType.CLINICIAN, "R03")
    offer = {"person": clinic.person, "to": clinic.doc2, "fallback": doc3,
             "note": "Needs follow-up next week"}
    handoff_id = body(clinic.post("clinician/handoffs", offer, subject="doc"))["handoff"]["id"]
    url = f"clinician/handoffs/{handoff_id}/"
    assert clinic.post(url + "decline", {"reason": "On leave until Monday"},
                       subject="doc2").status_code == 200
    with tenant_transaction(clinic.clinic.ctx):
        events = [e for e in evidence.recent_events(200) if e["object"] == f"handoff:{handoff_id}"]
    declined = [e for e in events if e["action"] == "handoff.declined"]
    assert len(declined) == 1
    assert declined[0]["actor"] == clinic.doc2           # who said no
    assert declined[0]["outcome"] == "allowed"
    assert declined[0]["reason"] == "offered"            # it was offered on, to the fallback
    shown = body(clinic.get("clinician/handoffs", subject="doc"))["sent"][0]
    assert shown["holder"] == doc3 and shown["decline_reason"] == "On leave until Monday"
