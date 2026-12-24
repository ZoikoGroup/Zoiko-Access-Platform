# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""GHE-18 AT-05 (DEV-877, DEV-884): where a clinic enforces credentials, a doctor whose
registration has expired, or is limited to a UK nation other than the clinic's, cannot accept a
hand-off. Nations come from a fixed list of four, by code."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.trust import api as trust
from modules.trust.models import Actor, Qualification
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def body(r):
    return json.loads(r.content)


def registration(clinic, who, *, days=100, area=""):
    with tenant_transaction(clinic.clinic.ctx):
        Qualification.objects.filter(actor__public_id=who).delete()
        Qualification.objects.create(
            actor=Actor.objects.get(public_id=who), kind="registration", title="GMC",
            issuer="GMC", status="verified", added_by_ref="system", area=area,
            expires_on=dt.date.today() + dt.timedelta(days=days),
            cell_id=clinic.clinic.ctx.cell_id, tenant_id=clinic.clinic.ctx.tenant_id)


def enforcing(clinic, nation="GB-SCT"):
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    assert clinic.post("staff/settings", {"privileges_enforced": True},
                       subject="boss").status_code == 200
    if nation is not None:
        r = clinic.post("staff/settings", {"nation": nation}, subject="boss")
        assert r.status_code == 200 and body(r)["nation"] == nation, r.content


def offered(clinic):
    made = clinic.post("clinician/handoffs", {"person": clinic.person, "to": clinic.doc2,
                                              "note": "Needs follow-up next week"}, subject="doc")
    assert made.status_code == 201, made.content
    return f"clinician/handoffs/{body(made)['handoff']['id']}/accept"


def test_an_expired_registration_blocks_the_handoff(exchange_world):
    _, clinic, _ = exchange_world
    enforcing(clinic)
    registration(clinic, clinic.doc2, days=-1)
    refused = clinic.post("clinician/handoffs",
                          {"person": clinic.person, "to": clinic.doc2,
                           "note": "Needs follow-up next week"}, subject="doc")
    assert refused.status_code == 422 and body(refused)["fields"] == ["to"]     # DEV-852
    registration(clinic, clinic.doc2, days=100)
    assert clinic.post(offered(clinic), {}, subject="doc2").status_code == 200


def test_a_registration_for_another_nation_blocks_the_handoff(exchange_world):
    _, clinic, _ = exchange_world
    enforcing(clinic, nation="GB-SCT")
    registration(clinic, clinic.doc2, area="GB-ENG")
    url = offered(clinic)
    refused = clinic.post(url, {}, subject="doc2")
    assert refused.status_code == 403 and body(refused)["fields"] == ["credentials"]
    registration(clinic, clinic.doc2, area="GB-SCT")
    assert clinic.post(url, {}, subject="doc2").status_code == 200


def test_a_limited_registration_does_not_count_where_the_nation_is_not_set(exchange_world):
    _, clinic, _ = exchange_world
    enforcing(clinic, nation=None)
    registration(clinic, clinic.doc2, area="GB-SCT")
    refused = clinic.post(offered(clinic), {}, subject="doc2")
    assert refused.status_code == 403 and body(refused)["fields"] == ["credentials"]


def test_a_registration_not_limited_to_a_nation_counts_at_every_site(exchange_world):
    _, clinic, _ = exchange_world
    enforcing(clinic, nation=None)
    registration(clinic, clinic.doc2, area="")
    assert clinic.post(offered(clinic), {}, subject="doc2").status_code == 200


def test_the_site_nation_comes_from_the_fixed_list(exchange_world):
    _, clinic, _ = exchange_world
    enforcing(clinic, nation=None)
    r = clinic.post("staff/settings", {"nation": "North"}, subject="boss")
    assert r.status_code == 422 and body(r)["fields"] == ["nation"]
    got = body(clinic.get("staff/settings", subject="boss"))
    assert got["nation"] == "" and [n["code"] for n in got["nations"]] == [
        "GB-ENG", "GB-SCT", "GB-WLS", "GB-NIR"]


def test_only_a_registration_can_be_limited_and_only_to_a_nation(exchange_world):
    _, clinic, _ = exchange_world
    new = {"kind": "degree", "title": "MBBS", "issuer": "A university", "area": "GB-WLS"}
    r = clinic.post("clinician/qualifications", new, subject="doc")
    assert r.status_code == 422 and "area" in body(r)["fields"]
    new.update(kind="registration", title="GMC", issuer="GMC", area="Wales")
    r = clinic.post("clinician/qualifications", new, subject="doc")
    assert r.status_code == 422 and "area" in body(r)["fields"]
    new["area"] = "GB-WLS"
    r = clinic.post("clinician/qualifications", new, subject="doc")
    assert r.status_code == 201, r.content
    assert [q["area"] for q in body(r)["qualifications"]] == ["GB-WLS"]
