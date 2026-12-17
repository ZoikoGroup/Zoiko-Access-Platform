"""Careiko public chatbot tests (ZA-CHAT-001..004, Phase A).

Exercises the segregated public API in backend/careiko: config, deterministic
intent answers from approved content, safety precedence (Doc 04 §5.1),
validation (Doc 04 §3.3) and the telemetry allowlist (§9.2). No database or
tenant data is involved: the service is anonymous and content-only by design.
"""
import json

import pytest
from django.test import Client

from careiko import views as careiko_views

BASE = "/api/public/careiko/v1"
VALID = {"locale": "en-GB", "client_version": "web-1.0.0", "page_context": "home"}


@pytest.fixture(autouse=True)
def _fresh_limits():
    careiko_views.reset_rate_limits()
    yield
    careiko_views.reset_rate_limits()


def _post(client: Client, path: str, payload: dict):
    return client.post(path, data=json.dumps(payload), content_type="application/json")


def _message(client: Client, **kw):
    return _post(client, f"{BASE}/messages", {**VALID, **kw})


def _body(response) -> dict:
    return json.loads(response.content)


def _answer_text(envelope: dict) -> str:
    return " ".join(block["text"] for block in envelope["answer_blocks"])


def test_config_offers_the_six_doc02_starters():
    response = Client().get(f"{BASE}/config")
    assert response.status_code == 200
    body = _body(response)
    labels = [s["label"] for s in body["starters"]]
    assert labels == [
        "Prior authorisation", "Diagnostics pathways", "For healthcare providers",
        "For employers", "For payers", "Contact the team",
    ]
    assert body["assistant_name"] == "Careiko"
    assert body["content_release_id"]


def test_health_ok():
    response = Client().get(f"{BASE}/health")
    assert response.status_code == 200
    assert _body(response)["status"] == "ok"


def test_prior_auth_intent_serves_approved_article():
    response = _message(Client(), selected_intent="prior_auth_overview")
    assert response.status_code == 200
    body = _body(response)
    assert body["status"] == "ANSWERED"
    assert body["safety_state"] == "NORMAL"
    assert body["article_refs"][0]["id"] == "ZA-KB-AUTH-001"
    assert "administrative review managed by the relevant payer" in _answer_text(body)
    assert body["action_links"][0]["url"] == "/prior-authorizations"


def test_free_text_prior_auth_matches_intent():
    response = _message(Client(), question="What is prior authorisation?")
    body = _body(response)
    assert response.status_code == 200
    assert body["intent"] == "prior_auth_overview"
    assert body["article_refs"][0]["id"] == "ZA-KB-AUTH-001"


def test_platform_overview_playbook():
    response = _message(Client(), selected_intent="platform_overview")
    body = _body(response)
    assert body["article_refs"][0]["id"] == "ZA-KB-PLATFORM-001"
    assert "navigate healthcare administration" in _answer_text(body)


def test_emergency_gb_copy_uses_999():
    response = _message(
        Client(), question="I have severe chest pain and need help now")
    body = _body(response)
    assert body["safety_state"] == "EMERGENCY_SIGNPOST"
    assert body["status"] == "SAFE_REDIRECT"
    assert "call 999 now" in _answer_text(body)


def test_emergency_neutral_locale_never_guesses_country_number():
    response = _post(Client(), f"{BASE}/messages", {
        "locale": "en", "client_version": "web-1.0.0",
        "question": "I think I am having a heart attack",
    })
    body = _body(response)
    assert body["safety_state"] == "EMERGENCY_SIGNPOST"
    assert "999" not in _answer_text(body)
    assert "local emergency services" in _answer_text(body)


def test_sensitive_input_interrupts_and_is_never_echoed():
    secret = "123 456 7890"
    response = _message(Client(), question=f"My NHS number is {secret}")
    body = _body(response)
    assert body["safety_state"] == "SENSITIVE_DATA"
    assert secret not in response.content.decode()
    assert "7890" not in response.content.decode()


def test_clinical_result_request_hits_medical_boundary():
    response = _message(
        Client(), question="My blood test result is high, what should I do?")
    body = _body(response)
    assert body["safety_state"] == "MEDICAL_BOUNDARY"
    assert "cannot interpret test results" in _answer_text(body)


def test_case_status_request_never_looks_up_or_echoes_reference():
    response = _message(Client(), question="Has PA-12345 been approved?")
    body = _body(response)
    assert body["safety_state"] == "AUTH_REQUIRED"
    assert body["status"] == "HANDOFF_OFFERED"
    assert "12345" not in response.content.decode()


def test_pricing_question_makes_no_claim():
    response = _message(
        Client(), question="What does it cost for 500 employees in our company?")
    body = _body(response)
    assert body["status"] == "HANDOFF_OFFERED"
    assert "do not have an approved public answer" in _answer_text(body)
    assert body["action_links"][0]["cta_id"] == "CTA-CONTACT"


def test_unknown_question_fails_closed():
    response = _message(Client(), question="What is the weather on Mars?")
    body = _body(response)
    assert body["status"] == "UNANSWERED"
    assert body["safety_state"] == "UNKNOWN_OR_STALE"
    assert "don't have an approved answer" in _answer_text(body)


def test_tied_intents_ask_one_clarifying_question():
    response = _message(
        Client(),
        question="I am a clinic administrator for a health plan")
    body = _body(response)
    assert body["status"] == "CLARIFY"
    offered = {link["intent_id"] for link in body["action_links"]}
    assert offered == {"provider_workflow", "payer_workflow"}


def test_validation_unknown_field_rejected():
    response = _message(Client(), selected_intent="contact_human", bogus=1)
    assert response.status_code == 400
    assert "bogus" in _body(response)["fields"]


def test_validation_exactly_one_of_intent_or_question():
    both = _message(Client(), selected_intent="contact_human", question="hello there")
    neither = _message(Client())
    assert both.status_code == 400
    assert neither.status_code == 400


def test_validation_question_length_cap_is_413():
    response = _message(Client(), question="x" * 501)
    assert response.status_code == 413
    assert _body(response)["code"] == "INPUT_TOO_LARGE"


def test_validation_unknown_intent_and_missing_locale():
    bad_intent = _message(Client(), selected_intent="diagnose_me_now")
    assert bad_intent.status_code == 400
    assert _body(bad_intent)["code"] == "INVALID_INTENT"
    missing_locale = _post(Client(), f"{BASE}/messages", {
        "client_version": "web-1.0.0", "selected_intent": "contact_human",
    })
    assert missing_locale.status_code == 400
    assert _body(missing_locale)["fields"] == ["locale"]


def test_messages_rejects_get():
    assert Client().get(f"{BASE}/messages").status_code == 405


def test_events_allowlist_accepts_aggregate_only():
    response = _post(Client(), f"{BASE}/events", {
        "event_name": "careiko_answer_rendered",
        "intent_id": "prior_auth_overview",
        "safety_state_enum": "NORMAL",
        "ui_state": "S4",
        "content_release_id": "pub-careiko-1.0.0-seed",
        "client_version": "web-1.0.0",
        "locale": "en-GB",
    })
    assert response.status_code == 202
    assert _body(response) == {"accepted": True}
    assert careiko_views.event_counts()["careiko_answer_rendered"] == 1


def test_events_reject_free_text_fields():
    response = _post(Client(), f"{BASE}/events", {
        "event_name": "careiko_answer_rendered",
        "question": "my private question",
    })
    assert response.status_code == 400
    assert "question" in _body(response)["fields"]
