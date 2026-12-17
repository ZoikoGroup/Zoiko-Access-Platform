"""GHE-18 AT-25 (DEV-636): support impersonation and global superuser access are refused.

Zoiko has no "act as" or "log in as" for anyone. The one way to name another person on a request,
the X-Zoiko-Acting-For header (a family member choosing whose account they are in, DEV-443), only
ever narrows what a login may already reach. There is no superuser: Django's auth and admin apps
are not installed, and a database login that can skip row-level security stops the start
(DEV-018, test_db_role.py)."""
import json
import re

import pytest
from django.conf import settings
from django.urls import URLPattern, URLResolver, get_resolver

from modules.trust import api as trust
from tests.test_api import Web, book

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
ACTING = "HTTP_X_ZOIKO_ACTING_FOR"


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def web():
    return Web()


def routes(patterns=None, prefix=""):
    for p in patterns if patterns is not None else get_resolver().url_patterns:
        if isinstance(p, URLResolver):
            yield from routes(p.url_patterns, prefix + str(p.pattern))
        elif isinstance(p, URLPattern):
            yield prefix + str(p.pattern)


# ------------------------------------------------------------------ nothing to impersonate with
def test_there_is_no_route_to_act_as_or_log_in_as_someone_else():
    found = list(routes())
    assert len(found) > 50                                        # the walk really ran
    banned = re.compile(r"imperson|sudo|log_?in_?as|become|switch_?user|masquerade|"
                        r"superuser|(^|/)admin(/|$)", re.I)
    assert [r for r in found if banned.search(r)] == []


def test_there_is_no_superuser_to_be():
    for app in ("django.contrib.admin", "django.contrib.auth", "django.contrib.sessions"):
        assert app not in settings.INSTALLED_APPS


# ------------------------------------------------------------------ naming a patient gains nothing
def test_support_naming_a_patient_gets_nothing_of_theirs(web):
    _, person = web.patient("pat")
    assert book(web, web.slots[0]["public_id"]).status_code == 201
    web.login("sup", trust.ActorType.SUPPORT, "R11")
    me = web.get("me", subject="sup", **{ACTING: person}).json()
    assert me["type"] == "support" and person not in me.get("persons", [])
    for path in ("staff/patients", f"people/{person}/coverage"):     # patient data: refused
        r = web.get(path, subject="sup", **{ACTING: person})
        assert r.status_code in (403, 404) and person not in r.content.decode(), path
    # Support reads booking metadata by its role (policy R11 "booking": read, ORG). Naming the
    # patient changes nothing: the same rows with the header as without it.
    plain = web.get("bookings", subject="sup").json()
    assert web.get("bookings", subject="sup", **{ACTING: person}).json() == plain


def test_support_sees_bookings_without_whose_they_are(web):
    """DEV-642: support's booking rows carry no patient record id or name; the clinic's do."""
    _, person = web.patient("pat")
    assert book(web, web.slots[0]["public_id"]).status_code == 201
    web.login("sup", trust.ActorType.SUPPORT, "R11")
    rows = web.get("bookings", subject="sup").json()["bookings"]
    assert rows and all(r["person"] is None and r["patient_name"] is None for r in rows)
    assert person not in json.dumps(rows)
    web.staff("desk")
    theirs = web.get("bookings", subject="desk").json()["bookings"]
    assert [r["person"] for r in theirs] == [person]


def test_clinic_staff_naming_a_patient_are_still_themselves(web):
    _, person = web.patient("pat")
    staff = web.staff("desk")
    me = web.get("me", subject="desk", **{ACTING: person}).json()
    assert me["actor"] == staff and me["type"] != "patient"
    assert person not in me.get("persons", [])


def test_a_patient_naming_another_patient_reaches_no_one(web):
    _, mine = web.patient("pat")
    _, theirs = web.patient("other")
    assert book(web, web.slots[0]["public_id"], subject="other").status_code == 201
    r = web.get(f"people/{theirs}/coverage", subject="pat", **{ACTING: theirs})
    assert r.status_code in (403, 404) and theirs not in r.content.decode()
    listed = web.get("bookings", subject="pat", **{ACTING: theirs})
    assert theirs not in listed.content.decode()
    assert web.get("me", subject="pat", **{ACTING: theirs}).json()["persons"] == [mine]
