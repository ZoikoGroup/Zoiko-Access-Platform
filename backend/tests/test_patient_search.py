"""Staff find a patient by the start of a name word, across the whole registry (DEV-796)."""

import json

import pytest
from django.db import connection

from foundation.cell_context import tenant_transaction
from modules.trust import api as trust
from tests.test_api import Web

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def _save(web, person, name):
    return web.post(f"people/{person}/profile", {"name": name}, subject="pat")


def _search(web, q, extra=""):
    r = web.get(f"staff/patients?q={q}{extra}", subject="ops")
    return r.status_code, (json.loads(r.content) if r.status_code == 200 else {})


def _world():
    web = Web()
    web.staff("ops")
    web.patient("pat")
    person = json.loads(web.get("profile", subject="pat").content)["profiles"][0]["person"]
    with tenant_transaction(web.clinic.ctx):
        trust.link_person_to_site(person, web.clinic.org, "booking")
    return web, person


def test_a_name_is_found_by_the_start_of_any_word_and_not_by_the_middle():
    web, person = _world()
    assert _save(web, person, "Asha Rao Fernandes").status_code == 200
    for q in ("Ash", "asha", "fern", "Rao%20Asha", "Fernandes"):
        code, body = _search(web, q)
        assert code == 200 and [p["id"] for p in body["patients"]] == [person], q
    for q in ("sha", "ndes", "Zzz"):                     # not the start of any word
        assert _search(web, q)[1]["patients"] == [], q


def test_a_changed_name_is_found_by_the_new_name_only():
    web, person = _world()
    _save(web, person, "Asha Rao")
    _save(web, person, "Meera Iyer")
    assert _search(web, "Asha")[1]["patients"] == []
    assert [p["id"] for p in _search(web, "Meera")[1]["patients"]] == [person]


def test_search_works_page_by_page_and_by_reference_start():
    web, person = _world()
    _save(web, person, "Asha Rao")
    code, body = _search(web, "Asha", "&limit=1")
    assert code == 200 and len(body["patients"]) == 1 and body["next_cursor"] is None
    assert [p["id"] for p in _search(web, person[:8])[1]["patients"]] == [person]


def test_a_search_under_three_letters_is_refused_and_nothing_readable_is_stored():
    web, person = _world()
    _save(web, person, "Asha Rao")
    assert _search(web, "As")[0] == 422
    with connection.cursor() as cur:
        cur.execute("select key from trust_personnamekey")
        stored = [row[0] for row in cur.fetchall()]
    assert stored and all(len(k) == 64 and "asha" not in k.lower() for k in stored)
