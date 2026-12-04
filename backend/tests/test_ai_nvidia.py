"""NVIDIA NIM as a second outside-model provider for staff reply drafting (NOT Claude).

Same rails as the Claude provider (test_ai_claude.py): AI_PROVIDER=nvidia + a server-side
NVIDIA_API_KEY + a valid two-person permit pinning THIS model+prompt; personal details removed
first; nothing of the text or answer stored; a missing key / failure / refusal gives an empty
draft, never an error. NOTE: repo decision DEV-399 names Claude only; this provider would need
that decision amended + contract + privacy review. No real key is used here.
"""
import json
from typing import Any

import pytest

from modules.ai import api as ai
from modules.ai import nvidia, providers

SECRET = "My name is Jane Doe, born 12/03/1980, NHS 9434765919, call 07700 900123 or jane@x.org"
FAKE_KEY = "nvapi-test-not-a-real-key"


class FakeResponse:
    """Stands in for an http.client.HTTPResponse: context manager yielding `body`."""

    def __init__(self, payload: Any):
        self.payload = payload

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


def completion(text: Any, finish_reason: str = "stop") -> dict[str, Any]:
    return {"id": "chatcmpl-x",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                         "finish_reason": finish_reason}]}


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv(nvidia.ENV_KEY, FAKE_KEY)
    return FAKE_KEY


# ------------------------------------------------------------------ what is sent where
def test_nvidia_gets_only_redacted_text_fixed_prompt_and_model(key, monkeypatch):
    sent: list[Any] = []

    def fake_urlopen(request, timeout=0):
        sent.append(request)
        return FakeResponse(completion("We can move your appointment."))

    monkeypatch.setattr(nvidia.urllib.request, "urlopen", fake_urlopen)
    assert nvidia.draft_reply(SECRET) == "We can move your appointment."
    [request] = sent
    assert request.full_url == nvidia.DEFAULT_BASE_URL + "/chat/completions"
    assert request.method == "POST"
    body = request.data.decode("utf-8")
    # the secret key travels in the header only; personal details are redacted from the body
    assert FAKE_KEY not in body
    assert request.headers["Authorization"] == "Bearer " + FAKE_KEY
    payload = json.loads(body)
    assert payload["model"] == nvidia.DEFAULT_MODEL
    assert payload["messages"][0] == {"role": "system", "content": nvidia.SYSTEM_PROMPT}
    user = payload["messages"][1]["content"]
    # same redaction as the Claude provider: emails, phones, dates, long numbers, links, postcodes
    for gone in ("12/03/1980", "9434765919", "07700", "jane@x.org"):
        assert gone not in user
    assert payload["max_tokens"] == nvidia.MAX_TOKENS and payload["stream"] is False


def test_no_key_nothing_is_sent_anywhere(monkeypatch):
    monkeypatch.delenv(nvidia.ENV_KEY, raising=False)
    monkeypatch.setattr(nvidia, "_api_key", lambda: "")  # no key in env or settings
    called: list[Any] = []
    monkeypatch.setattr(nvidia.urllib.request, "urlopen",
                        lambda *a, **k: called.append((a, k)))
    assert nvidia.draft_reply("hello") == ""
    assert called == []                                          # no request made without a key


# ------------------------------------------------------------------ fail safe -> empty draft
def test_a_failure_refusal_or_empty_answer_gives_an_empty_draft_never_error(key, monkeypatch):
    import urllib.error

    def boom(*a, **k):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(nvidia.urllib.request, "urlopen", boom)
    assert nvidia.draft_reply("hello") == ""                         # connection error

    def timeout(*a, **k):
        raise TimeoutError("slow")

    monkeypatch.setattr(nvidia.urllib.request, "urlopen", timeout)
    assert nvidia.draft_reply("hello") == ""                         # timeout

    monkeypatch.setattr(
        nvidia.urllib.request, "urlopen",
        lambda *a, **k: FakeResponse(completion("x", finish_reason="content_filter")))
    assert nvidia.draft_reply("hello") == ""                         # safety refusal

    monkeypatch.setattr(nvidia.urllib.request, "urlopen",
                        lambda *a, **k: FakeResponse(completion("   ")))
    assert nvidia.draft_reply("hello") == ""                         # empty content

    monkeypatch.setattr(nvidia.urllib.request, "urlopen",
                        lambda *a, **k: FakeResponse({"choices": []}))
    assert nvidia.draft_reply("hello") == ""                         # no choice

    monkeypatch.setattr(nvidia.urllib.request, "urlopen",
                        lambda *a, **k: FakeResponse("not-json-object"))
    assert nvidia.draft_reply("hello") == ""                         # malformed body shape


def test_bad_json_from_the_api_is_an_empty_draft(key, monkeypatch):
    class Broken(FakeResponse):
        def read(self) -> bytes:
            return b"<html>not json</html>"

    monkeypatch.setattr(nvidia.urllib.request, "urlopen", lambda *a, **k: Broken(None))
    assert nvidia.draft_reply("hello") == ""


def test_list_shaped_content_is_joined(key, monkeypatch):
    parts = [{"type": "text", "text": "We can "}, {"type": "text", "text": "move it."}]
    monkeypatch.setattr(nvidia.urllib.request, "urlopen",
                        lambda *a, **k: FakeResponse(completion(parts)))
    assert nvidia.draft_reply("hello") == "We can move it."


def test_model_and_base_url_come_from_settings_or_env(settings, monkeypatch):
    settings.NVIDIA_MODEL = ""
    monkeypatch.delenv("NVIDIA_MODEL", raising=False)
    assert nvidia.model() == nvidia.DEFAULT_MODEL
    monkeypatch.setenv("NVIDIA_MODEL", "meta/llama-3.1-70b-instruct")
    assert nvidia.model() == "meta/llama-3.1-70b-instruct"
    settings.NVIDIA_BASE_URL = "http://localhost:8001/v1/"
    assert nvidia.base_url() == "http://localhost:8001/v1"           # trailing slash trimmed


def test_the_key_is_read_from_server_env_only_and_never_returned(monkeypatch, settings):
    monkeypatch.setenv(nvidia.ENV_KEY, "  " + FAKE_KEY + "  ")
    assert nvidia._api_key() == FAKE_KEY                             # trimmed
    monkeypatch.delenv(nvidia.ENV_KEY, raising=False)
    settings.NVIDIA_API_KEY = ""                                     # nothing in settings either
    assert nvidia._api_key() == ""


# ------------------------------------------------------------------ wired in, permit still gates
def test_switched_on_the_permit_pins_exactly_this_model_and_prompt(settings):
    settings.AI_PROVIDER = "nvidia"
    try:
        providers.register_builtin()
        model, prompt = ai.feature_digests(ai.REPLY_DRAFT)
        assert model == ai.digest(nvidia.model()) and prompt == ai.digest(nvidia.SYSTEM_PROMPT)
    finally:
        settings.AI_PROVIDER = ""
        providers.register_builtin()
    assert ai.feature_digests(ai.REPLY_DRAFT) == (None, None)        # back to the template


def test_default_provider_is_still_the_fixed_template(settings):
    settings.AI_PROVIDER = ""
    providers.register_builtin()
    assert ai.feature_digests(ai.REPLY_DRAFT) == (None, None)
