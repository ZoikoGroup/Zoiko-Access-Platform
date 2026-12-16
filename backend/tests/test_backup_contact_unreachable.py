"""GHE-16 TC29: when the backup contact cannot be reached either, the escalation stays open with
every try counted, is still listed for the clinic, and still raises its one safety incident."""

import pytest

from modules.orchestration import api as orchestration
from tests.test_orchestration import accepted, dev_login, escalations, p, post, tick  # noqa: F401
from tests.test_platform import Platform
from tests.test_unresolved_escalations import later, raised

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def test_a_backup_that_does_not_answer_either_keeps_it_open_and_counted(p):  # noqa: F811
    accepted(p)
    tick(p, 120)
    [esc] = escalations(p)
    url = f"staff/workflows/escalations/{esc['public_id']}/record"
    first = post(p, url, {"reached": False, "note": "No answer from the lab",
                          "fallback_owner": p.ops2_id}, "ops")
    assert first.status_code == 200
    second = post(p, url, {"reached": False, "note": "Backup did not answer either",
                           "fallback_owner": p.desk}, "ops2")
    assert second.status_code == 200
    [still] = escalations(p)
    assert still["public_id"] == esc["public_id"]
    assert still["status"] == "open" and still["attempts"] == 2     # both tries are on record
    assert still["owner"] == p.desk                                # and it is with a person


def test_it_is_never_closed_by_the_failures_alone(p):  # noqa: F811
    accepted(p)
    tick(p, 120)
    [esc] = escalations(p)
    url = f"staff/workflows/escalations/{esc['public_id']}/record"
    for who in ("ops", "boss", "boss", "boss"):         # the owner, then the administrator
        post(p, url, {"reached": False, "note": "Nobody picked up"}, who)
    [still] = escalations(p)
    assert still["status"] == "open" and still["attempts"] == 4


def test_with_nobody_reached_it_raises_one_incident_and_not_more(p):  # noqa: F811
    platform = Platform()
    accepted(p)
    tick(p, 120)
    [esc] = escalations(p)
    url = f"staff/workflows/escalations/{esc['public_id']}/record"
    post(p, url, {"reached": False, "note": "No answer"}, "ops")
    post(p, url, {"reached": False, "note": "Backup did not answer", "fallback_owner": p.ops2_id},
         "ops")
    assert orchestration.unresolved.check(clock=later(200)) == 1       # one escalation waits
    assert orchestration.unresolved.check(clock=later(400)) == 1       # still waits ...
    assert len(raised(platform)) == 1                                  # ... but one incident only


def test_a_note_is_still_needed_for_every_failed_try(p):  # noqa: F811
    accepted(p)
    tick(p, 120)
    [esc] = escalations(p)
    url = f"staff/workflows/escalations/{esc['public_id']}/record"
    assert post(p, url, {"reached": False, "note": ""}, "ops").status_code == 422
