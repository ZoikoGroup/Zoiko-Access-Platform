# ruff: noqa: F811  (the web fixture is shared with test_team)
"""DEV-445: the full audit viewer. An administrator searches the whole trail by who, what, result,
record and day, a page at a time, opens one entry to see everything stored on it and whether its
seal holds, and every look is itself recorded. Nobody else may read it."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.trust import api as trust
from tests.test_team import dev_login, directory, invite, web  # noqa: F401  (fixtures)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def search(web, subject="boss", **query):
    path = "staff/audit" + ("?" + "&".join(f"{k}={v}" for k, v in query.items()) if query else "")
    return web.get(path, subject=subject)


def found(web, **query):
    r = search(web, **query)
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def test_only_someone_with_the_evidence_right_may_read_it(web):
    web.patient("pat")
    web.login("hr", trust.ActorType.EMPLOYER_USER, "R08")
    for outsider in ("pat", "hr"):
        assert search(web, subject=outsider).status_code == 403
        assert web.get("staff/audit/1", subject=outsider).status_code == 403
    assert search(web).status_code == 200
    assert search(web, subject="desk").status_code == 200       # the rules give staff this right


def test_newest_first_with_names_and_families(web):
    invite(web, "a@example.org")
    data = found(web)
    seqs = [e["seq"] for e in data["events"]]
    assert seqs == sorted(seqs, reverse=True) and seqs
    assert "staff" in data["families"] and "auth" in data["families"]
    invited = next(e for e in data["events"] if e["action"] == "staff.invite")
    assert invited["actor_label"] and invited["actor_label"] != ""


def test_filters_narrow_the_trail(web):
    invite(web, "a@example.org")
    invite(web, "b@example.org", subject="desk")                    # refused
    boss = {m["login"]: m["id"] for m in directory(web)["staff"]}["boss"]
    staff = found(web, action="staff")["events"]
    assert staff and all(e["action"].startswith("staff.") for e in staff)
    exact = found(web, action="staff.invite")["events"]
    assert {e["action"] for e in exact} == {"staff.invite"}
    denied = found(web, outcome="denied")["events"]
    assert denied and all(e["outcome"] == "denied" for e in denied)
    mine = found(web, actor=boss)["events"]
    assert mine and all(e["actor"] == boss for e in mine)
    one = exact[0]["object_ref"]
    assert all(e["object_ref"] == one for e in found(web, object=one)["events"])
    assert found(web, since="2001-01-01", until="2001-01-02")["events"] == []
    for bad in ({"outcome": "maybe"}, {"action": "DROP TABLE"}, {"since": "soon"},
                {"before": "x"}):
        assert search(web, **bad).status_code == 422


def test_pages_continue_without_gaps_or_repeats(web):
    for n in range(3):
        invite(web, f"p{n}@example.org")
    everything = [e["seq"] for e in found(web)["events"]]
    seen, cursor = [], None
    while True:
        page = found(web, **({"before": cursor} if cursor else {}))
        seen += [e["seq"] for e in page["events"]]
        cursor = page["next"]
        if not cursor:
            break
    assert set(everything) <= set(seen)                  # searching adds entries of its own
    assert len(seen) == len(set(seen)) and seen == sorted(seen, reverse=True)


def test_one_entry_shows_everything_and_whether_its_seal_holds(web):
    invite(web, "a@example.org")
    seq = found(web, action="staff.invite")["events"][0]["seq"]
    r = web.get(f"staff/audit/{seq}", subject="boss")
    assert r.status_code == 200
    event = json.loads(r.content)["event"]
    assert event["action"] == "staff.invite" and event["details"]["role"] == "R03"
    assert event["sealed_ok"] is True and event["linked_ok"] is True
    assert len(event["hash"]) == 64
    assert web.get("staff/audit/999999", subject="boss").status_code == 404


def test_looking_is_itself_recorded(web):
    found(web)
    found(web, action="auth")
    seq = found(web)["events"][0]["seq"]
    web.get(f"staff/audit/{seq}", subject="boss")
    with tenant_transaction(web.clinic.ctx):
        actions = list(AuditEvent.objects.filter(tenant_id=web.clinic.ctx.tenant_id)
                       .values_list("action", flat=True))
    assert actions.count("evidence.audit_searched") >= 3
    assert "evidence.audit_entry_viewed" in actions


def test_an_entry_says_where_it_came_from_and_what_was_asked(rls_probe):
    """GHE-13 T-49 (DEV-616): origin and scope, from what was sealed with the entry."""
    from foundation.cell_context import tenant_transaction
    from modules.evidence import api as evidence
    from modules.evidence.models import AuditEvent
    from modules.policy import api as policy
    from tests.test_policy import World

    world = World()
    with tenant_transaction(world.ctx):
        policy.decide(actor_public_id="nobody", operation="read:evidence",
                      purpose_code="OPERATIONS")
        seq = AuditEvent.objects.filter(action="access.decide").latest("chain_seq").chain_seq
        found = evidence.event_detail(seq)
    assert found is not None
    assert found["details"] == {"scope": "read:evidence"}
    assert found["origin"] == "other" and found["sealed_ok"] is True
