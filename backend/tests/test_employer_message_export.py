"""GHE-16 TC12 (DEV-631): an employer asks for an employee's messages, one by one or as an export.
Every way in is refused or shows nothing of them, while the employee's own export does carry them
(so the test is not passing only because there is nothing to find)."""
import json

import pytest

from tests.test_clinician import Practice
from tests.test_messaging import SECRET, dev_login, started  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture
def p():
    made = Practice()
    made.login("emp", "employer_user", "R08")
    return made


def test_the_employees_own_export_carries_their_messages(p):
    started(p)
    r = p.get("my/export", subject="pat")
    assert r.status_code == 200 and SECRET in r.content.decode()


def test_an_employer_cannot_export_or_read_an_employees_messages(p):
    thread = started(p)
    for path in ("my/export", "messages/threads", f"messages/threads/{thread}",
                 f"messages/threads/{thread}?person={p.person}",
                 "clinician/messages", f"people/{p.person}", "staff/contact-needs"):
        r = p.get(path, subject="emp")
        body = r.content.decode()
        assert r.status_code in (200, 403, 404), (path, r.status_code)
        assert SECRET not in body and thread not in body, f"{path} showed a message to an employer"
        if path.startswith(("my/export", "messages/")):
            assert r.status_code == 403, path               # refused outright (DEV-631)
    for path, payload in ((f"messages/threads/{thread}/reply", {"body": "From work"}),
                          (f"messages/threads/{thread}/close", {})):
        assert p.post(path, payload, subject="emp").status_code in (403, 404), path


def test_an_employer_asking_for_messages_by_person_gets_nothing(p):
    started(p)
    for path in (f"messages/threads?person={p.person}", f"my/export?person={p.person}"):
        r = p.get(path, subject="emp")
        assert SECRET not in r.content.decode(), path
        if r.status_code == 200:
            assert json.loads(r.content).get("threads", []) == []


@pytest.mark.parametrize("role,kind", [("R07", "payer_user"), ("R05", "facility_user"),
                                       ("R09", "facility_user")])
def test_no_other_outside_role_reads_a_patients_thread_either(p, role, kind):
    thread = started(p)
    p.login("outsider", kind, role)
    r = p.get(f"messages/threads/{thread}", subject="outsider")
    assert r.status_code == 403 and SECRET not in r.content.decode()


def test_the_patient_and_the_clinic_still_read_it(p):
    thread = started(p)
    for who in ("pat", "ops"):
        r = p.get(f"messages/threads/{thread}", subject=who)
        assert r.status_code == 200 and SECRET in r.content.decode(), who
