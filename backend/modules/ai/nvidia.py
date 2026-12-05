"""Drafting a staff reply with NVIDIA (OpenAI-compatible NIM chat completions): a second outside
model, same rails as claude.py. NOT CLAUDE. This module is only wired when AI_PROVIDER=nvidia.

* ONLY for drafting a reply that staff read, change and send themselves; never clinical content,
  never sent by itself. The permit gate (permits.py) still applies; only `message.reply_draft` may
  use an outside model (OUTSIDE_MODEL_FEATURES), no clinical lane can be authorized.
* Switched on only with AI_PROVIDER=nvidia and a server-side key NVIDIA_API_KEY read from the
  environment (never logged, never stored, never given to the model); plus an unexpired permit
  signed by a clinic administrator AND a Zoiko platform officer pinning THIS model + prompt
  fingerprint. Otherwise the fixed template answers.
* The text sent has had personal details removed (redact.py); nothing else about the patient is
  sent, and nothing of the text or the answer is stored (only fingerprints, runs.py).
* A missing key, a network failure, a timeout, a refusal/content filter or an empty answer gives
  an empty draft (quarantined), never an error text.

NOTE (honesty): docs/decisions/REGISTER.md DEV-399 currently says the ONE outside model allowed is
Claude, from Anthropic, and docs recorded UK-only data handling (DEV-418) + egress controls
(DEV-384). Using NVIDIA sends (redacted) text to NVIDIA's API instead; that decision would need
amending by the lead, a provider contract, a privacy review, and egress/residency approval. This
module is the technical plug-in only; it does not by itself make NVIDIA an approved provider.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

from .redact import redact

# OpenAI-compatible NVIDIA NIM endpoint; override with NVIDIA_BASE_URL for a self-hosted NIM.
DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"
# An instruct model on NVIDIA; permit must pin digest(model()). Override with NVIDIA_MODEL.
DEFAULT_MODEL = "meta/llama-3.1-8b-instruct"
# Same system prompt as the Claude provider: plain, short, no clinical advice, placeholders kept.
SYSTEM_PROMPT = (
    "You draft short, polite replies for the front-desk staff of a healthcare clinic, answering a "
    "patient's message. A member of staff will read, change and send your draft. Rules: reply "
    "only about practical matters (appointments, opening hours, forms, how to reach the clinic). "
    "Never give medical advice, a diagnosis, test interpretation or medication guidance: if the "
    "message asks for any, say a clinician will reply. If the message sounds urgent or like an "
    "emergency, tell the patient to call the clinic or emergency services now. Personal details "
    "have been replaced with placeholders such as [name] or [date]: keep them as placeholders. "
    "Write plain text, under 120 words, with no greeting name and no signature."
)
# Short output is wanted; cap well under typical NIM context limits.
MAX_TOKENS = 512
TIMEOUT_SECONDS = 30
ENV_KEY = "NVIDIA_API_KEY"  # name only; the value is read at call time, never logged or returned


def model() -> str:
    return str(getattr(settings, "NVIDIA_MODEL", "") or os.environ.get("NVIDIA_MODEL", "")
               or DEFAULT_MODEL)


def base_url() -> str:
    return str(getattr(settings, "NVIDIA_BASE_URL", "") or os.environ.get("NVIDIA_BASE_URL", "")
               or DEFAULT_BASE_URL).rstrip("/")


def _api_key() -> str:
    """The key, from server env only. Never logged, never echoed, never sent in the body."""
    return os.environ.get(ENV_KEY, "").strip() or str(getattr(settings, ENV_KEY, "") or "").strip()


def draft_reply(text: str) -> str:
    """The draft, or "" when NVIDIA could not or would not answer (fail safe, quarantined)."""
    key = _api_key()
    if not key:
        return ""  # no key -> nothing is sent anywhere
    payload = {
        "model": model(),
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": redact(text)},  # personal details removed first
        ],
        "max_tokens": MAX_TOKENS,
        "temperature": 0.2,
        "stream": False,
    }
    url = base_url() + "/chat/completions"
    if urllib.parse.urlparse(url).scheme not in ("https", "http"):
        return ""  # only http(s); a misconfigured base can never open file:/ or custom schemes
    request = urllib.request.Request(  # noqa: S310 - scheme checked just above
        url=url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + key,   # header only; never logged
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            body = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return ""  # connection error, HTTP error, timeout, bad JSON -> empty, never an error text
    try:
        [choice] = body.get("choices", [{}])[:1] or [{}]
        if str(choice.get("finish_reason", "")) in ("content_filter", "refusal"):
            return ""  # a safety refusal -> empty draft
        message = choice.get("message") or {}
        content = message.get("content")
        if isinstance(content, list):  # some NIM models return a list of parts
            content = "".join(
                str(part.get("text", "")) for part in content if isinstance(part, dict)
            )
        return (content or "").strip()
    except (AttributeError, IndexError, KeyError, TypeError):
        return ""
