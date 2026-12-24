"""The Messages helper (DEV-892): for a patient's message it suggests what it is about, a next step
from a fixed menu and a draft reply, for staff to check and send. Off without a permit, it changes
nothing, what leaves holds no date, time, name or amount, and urgent words always win."""
import json
import sys

import pytest

from foundation.cell_context import tenant_transaction
from modules.ai import api as ai
from modules.ai import assist, permits, providers, runs
from modules.trust import api as trust
from tests.test_ai_claude import FakeAnthropic, reply
from tests.test_billing import fee_in_place, invoice, issue
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def answer(category, action, option=None, draft="A short reply.", reason="Why.", **extra):
    return json.dumps({"category": category, "action": action, "option": option, "draft": draft,
                       "reason": reason, **extra})


# ------------------------------------------------------------------ the rules (no AI at all)
def ask(message, bookings=0, options=0, bills=0):
    out = assist.rules_assist(assist.facts_text(message, bookings=bookings, options=options,
                                                bills=bills))
    return assist.check(out, message=message, options=options)


def test_the_rules_sort_a_message_and_pick_a_next_step_without_any_ai():
    moved = ask("Can I move my appointment to another day?", bookings=1, options=2)
    assert (moved["category"], moved["action"], moved["option"]) == ("booking", "offer_times", "A")
    assert "[option A]" in moved["draft"]
    assert ask("Can I move my appointment?", bookings=1)["action"] == "reply_only"   # no free time
    assert ask("I need to cancel, sorry", bookings=1)["action"] == "point_to_cancel"
    assert ask("I need to cancel, sorry")["action"] == "reply_only"          # nothing to cancel
    assert ask("Why was I charged twice on my bill?", bills=1)["action"] == "explain_bill"
    assert ask("Are my blood test results back?")["action"] == "for_doctor"
    assert ask("Should I take two tablets of my medication?")["action"] == "for_doctor"
    assert ask("What are your opening hours?")["action"] == "reply_only"


def test_urgent_words_always_win_whatever_answers():
    for text in ("I have chest pain since this morning", "I can't breathe properly",
                 "I want to end my life", "My dad collapsed"):
        got = ask(text, bookings=1, options=3)
        assert (got["category"], got["action"]) == ("urgent", "call_now")
        assert got["draft"] == assist.DRAFTS["call_now"]
    # Even when the answering side says something else.
    said = answer("booking", "offer_times", option="A", draft="See you at [option A].")
    checked = assist.check(said, message="Chest pain, can I come earlier?", options=1)
    assert checked is not None and checked["action"] == "call_now"


@pytest.mark.parametrize("bad", [
    "not json at all",
    answer("booking", "explain_bill"),                         # the step does not fit
    answer("results", "reply_only"),                           # results always go to a doctor
    answer("clinical", "offer_times", option="A"),
    answer("booking", "offer_times", option="B"),              # only option A exists
    answer("booking", "offer_times", option="A", draft="Come at [option C]."),
    answer("other", "reply_only", option="A"),                 # an option with no offer
    answer("other", "reply_only", draft="Come at [option A]."),
    answer("booking", "offer_times", option="A", draft=""),
    answer("booking", "offer_times", option="A", draft="x" * 801),
    answer("triage", "reply_only"),                            # not on the menu
    answer("other", "reply_only", extra_field="?"),            # nothing more than the menu
])
def test_an_answer_that_does_not_fit_the_menu_gives_no_suggestion(bad):
    assert assist.check(bad, message="Can I come another day?", options=1) is None


def test_a_good_answer_is_kept_and_a_code_fence_is_allowed():
    good = answer("booking", "offer_times", option="A", draft="We can offer [option A].")
    kept = assist.check(f"```json\n{good}\n```", message="Another day?", options=1)
    assert kept is not None and kept["option"] == "A"
    assert assist.fill_times("We can offer [option A].", {"A": "Wed 01 Sep at 09:00"}) \
        == "We can offer Wed 01 Sep at 09:00."


# ------------------------------------------------------------------ Claude, when switched on
def test_claude_gets_the_fixed_prompt_and_only_the_prepared_text(monkeypatch):
    fake = FakeAnthropic(reply(answer("other", "reply_only")))
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    text = assist.facts_text("Hello [name]", bookings=0, options=0, bills=0)
    assert json.loads(assist.claude_assist(text))["action"] == "reply_only"
    [sent] = fake.sent
    assert sent["system"] == assist.SYSTEM_PROMPT and sent["messages"][0]["content"] == text
    monkeypatch.setitem(sys.modules, "anthropic", FakeAnthropic(reply("", stop="refusal")))
    assert assist.claude_assist(text) == ""
    monkeypatch.setitem(sys.modules, "anthropic", FakeAnthropic("fail"))
    assert assist.claude_assist(text) == ""


def test_only_claude_may_answer_and_its_model_and_prompt_are_pinned(settings):
    assert ai.ASSIST in permits.OUTSIDE_MODEL_FEATURES
    try:
        settings.AI_PROVIDER = "anthropic"
        providers.register_builtin()
        assert ai.feature_digests(ai.ASSIST) == (ai.digest(assist.model()),
                                                 ai.digest(assist.SYSTEM_PROMPT))
        settings.AI_PROVIDER = "nvidia"                    # not approved for the helper
        providers.register_builtin()
        assert ai.feature_digests(ai.ASSIST) == (None, None)
        assert runs._PROVIDERS[ai.ASSIST][0] is assist.rules_assist
    finally:
        settings.AI_PROVIDER = ""
        providers.register_builtin()


# ------------------------------------------------------------------ the staff route
@pytest.fixture
def p():
    practice = Practice()
    practice.boss = practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    setattr(practice, "boss2",  # noqa: B010
            practice.login("boss2", trust.ActorType.FACILITY_USER, "R13"))
    with tenant_transaction(practice.clinic.ctx):
        trust.link_person_to_site(practice.person, practice.clinic.org, "booking")
    return practice


def thread(p, body):
    made = p.post("messages/threads", {"subject": "A question", "body": body}, subject="pat")
    assert made.status_code == 201, made.content
    return json.loads(made.content)["thread"]["id"]


def permit_live(p, tools=assist.READ_TOOLS, steps=3):
    import datetime as dt

    from foundation.timeutil import utc_now
    boss, boss2 = p.boss, p.boss2
    with tenant_transaction(p.clinic.ctx):
        made = ai.create_permit(feature_id=ai.ASSIST, purpose="Sort messages for the front desk",
                                lane="A", level="A1", model_digest="a" * 64,
                                prompt_digest="b" * 64, created_by_ref=boss,
                                allowed_tools=list(tools), max_steps=steps)
        for state in ("QUALIFICATION", "DESIGN_CONTROL", "VALIDATION", "SANDBOX", "SHADOW",
                      "RELEASE_REVIEW"):
            ai.advance(made["id"], state, actor_ref=boss)
        ai.sign_off(made["id"], actor_ref=boss2)
        ai.zoiko_sign(made["id"], officer_ref="zoiko-officer")
        ai.advance(made["id"], "AUTHORIZED", actor_ref=boss,
                   expiry=utc_now() + dt.timedelta(days=30))


def helped(p, thread_id, who="ops"):
    return p.post(f"messages/threads/{thread_id}/assist", {}, subject=who)


def booked_with_free_times(p):
    assert p.add_times(p.doc, count=3).status_code == 201
    first = p.open_slots()[0]["id"]
    made = p.post("bookings", {"slot": first}, subject="pat", key="assist-booking-1")
    assert made.status_code == 201, made.content
    return first


def test_without_a_permit_there_is_no_suggestion_and_patients_never_get_one(p):
    tid = thread(p, "Can I move my appointment?")
    assert helped(p, tid).status_code == 403
    permit_live(p)
    assert helped(p, tid, who="pat").status_code == 403


def test_a_permit_without_the_three_reads_gives_no_suggestion(p):
    tid = thread(p, "Can I move my appointment?")
    permit_live(p, tools=("read.bookings",), steps=3)
    body = json.loads(helped(p, tid).content)
    assert body["decision"] == "REJECTED" and body["suggestion"] is None


def test_a_move_offers_a_free_time_and_changes_nothing(p):
    booked = booked_with_free_times(p)
    tid = thread(p, "Hi, can I move my appointment to another day please?")
    permit_live(p)
    r = helped(p, tid)
    assert r.status_code == 200, r.content
    got = json.loads(r.content)["suggestion"]
    assert (got["category"], got["action"], got["urgent"]) == ("booking", "offer_times", False)
    assert got["facts"]["upcoming"] == 1 and got["facts"]["open_bills"] == 0
    assert 1 <= got["facts"]["free_times"] <= 3                       # at most options A to C
    assert got["time"]["slot"] != booked and " at " in got["draft"]
    assert "[option" not in got["draft"]
    view = json.loads(p.get(f"messages/threads/{tid}", subject="ops").content)["thread"]
    assert len(view["messages"]) == 1                                 # nothing was sent
    still = [s["id"] for s in p.open_slots()]
    assert got["time"]["slot"] in still and booked not in still       # nothing was booked


def test_what_leaves_has_no_date_time_name_or_amount(p, monkeypatch):
    booked_with_free_times(p)
    fee_in_place(p, amount=12345)
    issue(p, invoice(p))
    seen: list[str] = []

    def provider(text: str) -> str:
        seen.append(text)
        return answer("billing", "explain_bill")

    monkeypatch.setitem(runs._PROVIDERS, ai.ASSIST, (provider, None, None, None))
    tid = thread(p, "Dear clinic, I am Jane Doe (jane@x.org, 07700 900123). Why is my bill "
                    "so high? My visit on 01/09/2027 at 09:00 was short.")
    permit_live(p)
    got = json.loads(helped(p, tid).content)["suggestion"]
    assert got["action"] == "explain_bill" and got["facts"]["open_bills"] == 1
    [sent] = seen
    for gone in ("jane@x.org", "07700", "01/09/2027", "2027", "123.45", "12345"):
        assert gone not in sent
    assert "upcoming_appointments: 1" in sent and "free_time_options: A" in sent
    assert "open_bills: 1" in sent


def test_an_urgent_message_gets_call_now_whatever_the_model_says(p, monkeypatch):
    booked_with_free_times(p)
    monkeypatch.setitem(runs._PROVIDERS, ai.ASSIST, (
        lambda _t: answer("booking", "offer_times", option="A", draft="Come at [option A]."),
        None, None, None))
    tid = thread(p, "I have chest pain, can I come earlier?")
    permit_live(p)
    got = json.loads(helped(p, tid).content)["suggestion"]
    assert got["urgent"] is True and got["action"] == "call_now" and got["time"] is None


def test_an_answer_off_the_menu_is_no_suggestion_not_an_error(p, monkeypatch):
    monkeypatch.setitem(runs._PROVIDERS, ai.ASSIST,
                        (lambda _t: "Sure! I think they want a new time.", None, None, None))
    tid = thread(p, "Can I move my appointment?")
    permit_live(p)
    r = helped(p, tid)
    assert r.status_code == 200 and json.loads(r.content)["suggestion"] is None


def test_a_clinic_proposes_the_helpers_permit_from_its_page_with_one_step_per_read(p, settings):
    try:
        settings.AI_PROVIDER = "anthropic"
        providers.register_builtin()
        r = p.post("staff/ai/permits", {
            "feature_id": ai.ASSIST, "purpose": "Sort messages for the front desk", "lane": "A",
            "level": "A1", "tools": "read.bookings, read.free_times, read.bills"}, subject="boss")
        assert r.status_code == 201, r.content
        made = json.loads(r.content)["permit"]
        assert made["max_steps"] == 3 and made["allowed_tools"] == list(assist.READ_TOOLS)
        from modules.ai.models import AiUsePermit
        with tenant_transaction(p.clinic.ctx):
            row = AiUsePermit.objects.get(public_id=made["id"])
        assert row.model_digest == ai.digest(assist.model())          # pinned to what answers
        assert row.prompt_digest == ai.digest(assist.SYSTEM_PROMPT)
    finally:
        settings.AI_PROVIDER = ""
        providers.register_builtin()
