"""Who is responsible for what (DEV-416): Zoiko's own named people once for the whole platform,
and each hospital's own set-up, with the gaps in words. Counts of roles only, never people."""
import json

import pytest

from modules.trust import api as trust
from tests.test_clinician import Practice
from tests.test_packs import call
from tests.test_readiness import make_world, name_everyone
from tests.test_referral import Clinic2

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def look(w, who="sam"):
    r = call(w, "GET", "platform/responsibilities", who=who)
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def hospital(body, name):
    return next(h for h in body["hospitals"] if h["name"] == name)


def test_zoiko_gaps_until_its_people_are_named_and_confirmed():
    w = make_world()
    before = look(w)["zoiko"]
    assert before["key_holders"] == [] and before["cto"] == [] and len(before["gaps"]) == 3
    name_everyone(w)
    after = look(w)["zoiko"]
    assert len(after["key_holders"]) == 2 and after["cto"] and after["clinical_safety_lead"]
    assert after["gaps"] == [] and after["support_officers"] >= 1 and after["safety_officers"] >= 1


def test_each_hospital_shows_its_own_people_and_gaps():
    w = make_world()
    alone = Practice()                          # no administrator at all
    named = Clinic2()                           # an administrator, and a referral answerer
    body = look(w)
    a = hospital(body, alone.clinic.tenant_name)
    assert a["administrators"] == 0 and a["receptionists"] >= 1 and a["doctors"] >= 1
    assert any("no administrator" in g for g in a["gaps"])
    assert any("answer referrals" in g for g in a["gaps"])
    b = hospital(body, named.clinic.tenant_name)
    assert b["administrators"] == 1 and any("only one administrator" in g for g in b["gaps"])
    assert b["sites_without_referral_answerer"] < b["sites"]    # its main site names one


def test_a_second_administrator_and_two_step_close_those_gaps():
    w = make_world()
    c = Clinic2()
    c.login("boss2", trust.ActorType.FACILITY_USER, "R13")
    from modules.trust.models import Tenant
    Tenant.objects.filter(public_id=c.clinic.tenant_public_id).update(staff_two_step_required=True)
    gaps = hospital(look(w), c.clinic.tenant_name)["gaps"]
    assert not any("administrator" in g for g in gaps) and not any("two-step" in g for g in gaps)


def test_only_counts_never_a_hospitals_staff_or_patients_by_name():
    w = make_world()
    c = Clinic2()
    text = json.dumps(look(w))
    for private in (c.person, "boss", "doc2", "pat", "ops"):
        assert f'"{private}"' not in text


def test_only_zoiko_staff_may_look():
    c = Clinic2()
    assert c.get("platform/responsibilities", subject="boss").status_code == 403
