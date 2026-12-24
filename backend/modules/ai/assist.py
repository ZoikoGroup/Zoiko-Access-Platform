"""The Messages helper (DEV-892): for one patient message, it sorts it, picks a next step from a
fixed menu, and drafts a reply. Staff read it, change it and send it themselves; it does nothing.

How it stays safe
* Off by default, like every AI feature: nothing runs without an authorized permit for
  `message.triage_assist`, and the permit names the three things it may read.
* It changes nothing. It reads the patient's upcoming bookings, the next free times of that service
  and the patient's open bills; it writes no booking, bill or message.
* What leaves the server, when an outside model answers, is the message with personal details
  removed (redact.py) and counts: how many bookings and open bills, and free times as options A, B,
  C. Never a date, a time, a name or an amount. The model may write "[option A]" in its draft, and
  only the server, for staff, fills in the time.
* The answer must fit the menu exactly; anything else is no suggestion.
* Urgent words always win: the server checks them itself, and then the only suggestion is to call
  now, with a fixed text, whatever the model said.
* Clinical questions (results, symptoms, medicines) are never answered: they go to a doctor.

Without an outside model (the default), the rules below answer, so the helper works with no AI at
all. With AI_PROVIDER=anthropic, Claude answers under the same rules (DEV-399's model).
"""
from __future__ import annotations

import json
import re
from typing import Any

from django.conf import settings

ASSIST = "message.triage_assist"
READ_TOOLS = ("read.bookings", "read.free_times", "read.bills")
OPTIONS = ("A", "B", "C")

CATEGORIES = ("booking", "cancel", "billing", "results", "clinical", "urgent", "other")
ACTIONS = ("offer_times", "point_to_cancel", "explain_bill", "for_doctor", "call_now", "reply_only")
# Which next steps fit which kind of message: anything else is no suggestion.
FITS: dict[str, frozenset[str]] = {
    "booking": frozenset({"offer_times", "reply_only"}),
    "cancel": frozenset({"point_to_cancel", "reply_only"}),
    "billing": frozenset({"explain_bill", "reply_only"}),
    "results": frozenset({"for_doctor"}),
    "clinical": frozenset({"for_doctor"}),
    "urgent": frozenset({"call_now"}),
    "other": frozenset({"reply_only"}),
}
MAX_DRAFT = 800
MAX_REASON = 200

# Words that make a message urgent. Checked by the server on the original text, whatever answers.
_URGENT = re.compile(
    r"\b(chest pains?|can'?t breathe|cannot breathe|struggling to breathe|short of breath|"
    r"unconscious|collapsed|fainted|seizure|fitting|stroke|face drooping|overdosed?|"
    r"suicid\w*|kill myself|end my life|self[- ]harm|bleeding (?:heavily|a lot|won'?t stop)|"
    r"severe (?:pain|bleeding|allergic)|anaphyla\w*|emergency)\b", re.IGNORECASE)

_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("results", re.compile(r"\b(results?|blood tests?|test came back|scan|x-?ray|mri|ultrasound|"
                           r"biopsy|swab)\b", re.IGNORECASE)),
    ("clinical", re.compile(r"\b(pain|ache|rash|fever|temperature|cough|dizz\w*|symptoms?|"
                            r"medicines?|medication|tablets?|dose|dosage|prescription|"
                            r"side[- ]effects?|allerg\w*|infection|swollen|vomit\w*)\b",
                            re.IGNORECASE)),
    ("cancel", re.compile(r"\b(cancel\w*|can'?t make it|cannot make it|won'?t be able to come|"
                          r"can'?t come|cannot come|no longer need)\b", re.IGNORECASE)),
    ("billing", re.compile(r"\b(bill|invoice|pay|paid|payment|charged?|refund|cost|fee|price|"
                           r"insurance|receipt)\b", re.IGNORECASE)),
    ("booking", re.compile(r"\b(re-?schedule|move|change|another (?:time|day)|different "
                           r"(?:time|day)|earlier|later|appointment|book\w*|slot|available)\b",
                           re.IGNORECASE)),
]

DRAFTS: dict[str, str] = {
    "offer_times": ("Thank you for your message. We can offer you [option A] instead. Please "
                    "reply to confirm, or tell us a time that suits you better."),
    "offer_times_none": ("Thank you for your message. We will look for another time for you and "
                         "reply as soon as we can."),
    "point_to_cancel": ("Thank you for letting us know. You can cancel your appointment in the "
                        "app under Appointments, or reply here and we will cancel it for you."),
    "explain_bill": ("Thank you for your message. Your bill is shown in the app under Bills, "
                     "with what it is for and how to pay. Reply here if anything looks wrong "
                     "and we will check it."),
    "for_doctor": ("Thank you for your message. A clinician will look at it and reply. If you "
                   "feel worse or it becomes urgent, call the clinic or emergency services now."),
    "call_now": ("If this is an emergency, call emergency services now. If it is urgent but not "
                 "an emergency, please call the clinic straight away rather than writing here."),
    "reply_only": ("Thank you for your message. A member of our team has read it and will reply "
                   "as soon as they can."),
}

SYSTEM_PROMPT = (
    "You help the front desk of a healthcare clinic with one patient message. You get the message, "
    "with personal details replaced by placeholders such as [name] or [date], and FACTS: how many "
    "upcoming appointments the patient has, which free times exist (as options A, B, C, never the "
    "times themselves) and how many open bills there are. Answer with ONE JSON object and nothing "
    'else: {"category": ..., "action": ..., "option": ..., "draft": ..., "reason": ...}. '
    "category is one of booking, cancel, billing, results, clinical, urgent, other. action is one "
    "of offer_times, point_to_cancel, explain_bill, for_doctor, call_now, reply_only, and must fit "
    "the category: booking -> offer_times or reply_only; cancel -> point_to_cancel or reply_only; "
    "billing -> explain_bill or reply_only; results and clinical -> for_doctor; urgent -> "
    "call_now; other -> reply_only. option is \"A\", \"B\" or \"C\" only with offer_times and only "
    "if that option exists, otherwise null. draft is a short, polite reply under 100 words for "
    "staff to read, change and send; to name an offered time write [option A] (or B, C) and never "
    "invent a time. Never give medical advice, a diagnosis, test interpretation or medication "
    "guidance: results and clinical questions go to a clinician. If anything sounds urgent, use "
    "urgent. Keep placeholders as they are. reason is one plain sentence for staff, under 25 words."
)
MAX_TOKENS = 16000


def facts_text(message: str, *, bookings: int, options: int, bills: int) -> str:
    """What the answering side gets: the (already redacted) message and counts. No dates, no
    times, no names, no amounts."""
    offered = ", ".join(OPTIONS[:options]) if options else "none"
    return (f"MESSAGE:\n{message}\n\nFACTS:\nupcoming_appointments: {bookings}\n"
            f"free_time_options: {offered}\nopen_bills: {bills}")


def _facts(text: str) -> dict[str, Any]:
    found = dict(re.findall(r"^(upcoming_appointments|free_time_options|open_bills): (.+)$",
                            text, re.MULTILINE))
    options = [o.strip() for o in found.get("free_time_options", "none").split(",")
               if o.strip() in OPTIONS]
    return {"bookings": int(found.get("upcoming_appointments", "0") or 0), "options": options,
            "bills": int(found.get("open_bills", "0") or 0)}


def urgent(text: str) -> bool:
    return bool(_URGENT.search(text or ""))


def rules_assist(text: str) -> str:
    """The built-in answer: keyword rules, no outside call. Same JSON as a model gives."""
    message = text.split("\n\nFACTS:", 1)[0].removeprefix("MESSAGE:\n")
    facts = _facts(text)
    category = "urgent" if urgent(message) else next(
        (name for name, rx in _RULES if rx.search(message)), "other")
    option = None
    if category == "urgent":
        action, reason = "call_now", "The message has words that may mean it is urgent."
    elif category in ("results", "clinical"):
        action = "for_doctor"
        reason = "It asks about health, results or medicines: for a clinician."
    elif category == "cancel":
        action = "point_to_cancel" if facts["bookings"] else "reply_only"
        reason = ("The patient wants to cancel an upcoming appointment." if facts["bookings"]
                  else "The patient mentions cancelling but has no upcoming appointment.")
    elif category == "billing":
        action = "explain_bill" if facts["bills"] else "reply_only"
        reason = ("The patient asks about a bill and has an open one." if facts["bills"]
                  else "The patient asks about money but has no open bill.")
    elif category == "booking":
        if facts["options"]:
            action, option = "offer_times", facts["options"][0]
            reason = "The patient wants another time and a free time exists."
        else:
            action, reason = "reply_only", "The patient wants another time; no free time was found."
    else:
        action, reason = "reply_only", "Nothing in the message matches a known request."
    draft = DRAFTS[action]
    return json.dumps({"category": category, "action": action, "option": option, "draft": draft,
                       "reason": reason})


def model() -> str:
    return str(getattr(settings, "AI_MODEL", "") or "claude-opus-5-5")


def claude_assist(text: str) -> str:
    """Claude's answer, or "" when it could not or would not answer (then: no suggestion)."""
    import anthropic

    client = anthropic.Anthropic()
    try:
        response = client.beta.messages.create(
            model=model(),
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": text}],
        )
    except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.APIStatusError):
        return ""
    if response.stop_reason == "refusal":
        return ""
    return "".join(b.text for b in response.content if b.type == "text").strip()


def fill_times(draft: str, labels: dict[str, str]) -> str:
    """For staff only: each [option A] in a draft becomes that time, as the clinic says it."""
    return re.sub(r"\[option ([A-Z])\]", lambda m: labels.get(m.group(1), m.group(0)), draft)


def check(output: str, *, message: str, options: int) -> dict[str, Any] | None:
    """The answer, only if it fits the menu exactly. Urgent words in the original message always
    give the fixed call-now suggestion, whatever the answer was."""
    if urgent(message):
        return {"category": "urgent", "action": "call_now", "option": None,
                "draft": DRAFTS["call_now"],
                "reason": "The message has words that may mean it is urgent."}
    text = (output or "").strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    try:
        got = json.loads(text)
    except ValueError:
        return None
    if not isinstance(got, dict) or set(got) != {"category", "action", "option", "draft", "reason"}:
        return None
    category, action, option = got["category"], got["action"], got["option"]
    draft, reason = got["draft"], got["reason"]
    if category not in CATEGORIES or action not in ACTIONS or action not in FITS[category]:
        return None
    if not isinstance(draft, str) or not isinstance(reason, str):
        return None
    draft, reason = draft.strip(), " ".join(reason.split())
    if not draft or len(draft) > MAX_DRAFT or len(reason) > MAX_REASON:
        return None
    named = set(re.findall(r"\[option ([A-Z])\]", draft))
    if action == "offer_times":
        if option not in OPTIONS[:options] or not named <= set(OPTIONS[:options]):
            return None
    elif option is not None or named:
        return None
    return {"category": category, "action": action, "option": option, "draft": draft,
            "reason": reason}
