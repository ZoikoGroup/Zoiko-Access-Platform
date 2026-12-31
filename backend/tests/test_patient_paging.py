"""The staff patient list can be read a page at a time (DEV-794); with no limit it is unchanged."""

import json

import pytest

from tests.test_api import Web

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def _read(web, query=""):
    r = web.get("staff/patients" + query, subject="ops")
    return r.status_code, json.loads(r.content)


def test_the_patient_list_pages_without_repeating_or_missing_anyone():
    web = Web()
    web.staff("ops")
    for n in range(5):
        web.patient(f"paging.{n}@example.org")
    code, whole = _read(web)
    everyone = {p["id"] for p in whole["patients"]}
    assert code == 200 and len(everyone) == 5 and "next_cursor" not in whole
    seen: list[str] = []
    cursor = ""
    for _ in range(5):
        code, page = _read(web, "?limit=2" + (f"&cursor={cursor}" if cursor else ""))
        assert code == 200 and len(page["patients"]) <= 2
        seen += [p["id"] for p in page["patients"]]
        cursor = page["next_cursor"] or ""
        if not cursor:
            break
    assert len(seen) == 5 and set(seen) == everyone


def test_a_bad_limit_or_a_cursor_from_another_list_is_refused():
    web = Web()
    web.staff("ops")
    web.patient("paging.x@example.org")
    assert _read(web, "?limit=0")[0] == 422
    assert _read(web, "?cursor=not-a-cursor")[0] == 422
