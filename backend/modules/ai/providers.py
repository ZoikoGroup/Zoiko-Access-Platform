"""What answers an AI feature.

Default: a fixed template. It calls nothing outside this server and never repeats what it was
given, so no patient data can leave through it. Two outside-model providers are wired for the
single `message.reply_draft` feature, each OFF unless selected AND keyed AND permitted, each
PII-redacted, nothing stored: Claude (AI_PROVIDER=anthropic, DEV-399) and NVIDIA NIM
(AI_PROVIDER=nvidia, second outside model; needs the DEV-399 decision amended; see nvidia.py).
Any other provider plugs in through `register_provider`.
"""

from __future__ import annotations

from .runs import register_provider

REPLY_DRAFT = "message.reply_draft"
_TEMPLATE = (
    "Thank you for your message. A member of our team has read it and will reply as soon as "
    "they can. If this is urgent, please call the clinic or emergency services."
)


def reply_draft(_input_text: str) -> str:
    return _TEMPLATE


def register_builtin() -> None:
    """The reply draft's provider: Claude when AI_PROVIDER is "anthropic", NVIDIA NIM when it is
    "nvidia" (pinned by the fingerprints of its model and prompt), otherwise the fixed template."""
    from django.conf import settings

    provider = getattr(settings, "AI_PROVIDER", "")
    if provider == "anthropic":
        from . import claude
        from .runs import digest

        register_provider(REPLY_DRAFT, claude.draft_reply, model_digest=digest(claude.model()),
                          prompt_digest=digest(claude.SYSTEM_PROMPT))
        return
    if provider == "nvidia":
        # A SECOND outside model (not Claude): NVIDIA NIM, OpenAI-compatible. Same rails; off
        # unless AI_PROVIDER=nvidia AND a server-side NVIDIA_API_KEY AND a valid permit pinning
        # this model+prompt. See nvidia.py; the docs' DEV-399 provider decision would need amending.
        from . import nvidia
        from .runs import digest

        register_provider(REPLY_DRAFT, nvidia.draft_reply, model_digest=digest(nvidia.model()),
                          prompt_digest=digest(nvidia.SYSTEM_PROMPT))
        return
    register_provider(REPLY_DRAFT, reply_draft)
