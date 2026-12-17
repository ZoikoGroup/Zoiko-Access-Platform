"""A printed letter for "contact this patient another way" (GHE-16 TC39, DEV-620).

When an important update cannot reach a patient digitally, or they asked for a letter, staff can
print one from the work item. The wording is Zoiko's own and fixed for each kind of update: it says
only that something changed and asks the patient to contact the clinic, never the clinical detail.

  * Large print: the same words in a large, clear type when the patient needs large print.
  * Easy read: short sentences in plain words when the patient needs easy read.
  * Braille, an interpreter or a sign-language interpreter: the app cannot produce these. The page
    says so on screen (not on the printed letter), so a person arranges them.

The page is plain HTML with its own print styles and no scripts. Every value is escaped.
"""
from __future__ import annotations

from typing import Any

from django.utils.html import escape

from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import utc_now
from modules.evidence.api import AuditOutcome, record

from .contact_needs import get_fallback

# Fixed wording for each important update: (heading, standard paragraphs, easy-read sentences).
# "{clinic}" is replaced by the clinic's name (escaped).
WORDING: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "booking_cancelled": (
        "Your appointment has been cancelled",
        ("We are writing to tell you that an appointment you had with {clinic} has been "
         "cancelled.",
         "If you still need to be seen, please contact the clinic and we will help you book a "
         "new time."),
        ("You had an appointment with {clinic}.",
         "The appointment is cancelled.",
         "You do not need to go.",
         "Do you still need to see someone?",
         "Please contact the clinic. We will help you find a new time."),
    ),
    "booking_rescheduled": (
        "Your appointment has been moved",
        ("We are writing to tell you that an appointment you had with {clinic} has been moved "
         "to a different time.",
         "Please contact the clinic to check the new date and time, or if the new time does not "
         "suit you."),
        ("You have an appointment with {clinic}.",
         "The time of the appointment has changed.",
         "Please contact the clinic.",
         "They will tell you the new day and time."),
    ),
    "booking_no_show": (
        "We missed you at your appointment",
        ("You were booked to see {clinic}, but the clinic did not see you at the appointment.",
         "If you still need to be seen, please contact the clinic to book a new time."),
        ("You had an appointment with {clinic}.",
         "We did not see you there.",
         "Do you still need to see someone?",
         "Please contact the clinic to get a new time."),
    ),
    "referral_needs_info": (
        "We need a little more information",
        ("{clinic} needs a little more information before your referral can go ahead.",
         "Please contact the clinic so they can tell you what is needed."),
        ("{clinic} is helping you see someone else.",
         "They need to know a bit more first.",
         "Please contact the clinic."),
    ),
    "referral_declined": (
        "Your referral could not go ahead",
        ("A referral made for you by {clinic} was not accepted.",
         "Please contact the clinic to talk about what happens next."),
        ("{clinic} asked for you to see someone else.",
         "This could not happen.",
         "Please contact the clinic.",
         "They will talk to you about what to do next."),
    ),
}

CLOSING = ("If you would like this letter in another way, such as large print, easy read or "
           "braille, or you need an interpreter, please tell the clinic.")
CLOSING_EASY = ("Tell the clinic if you need this letter in a different way, or need help to "
                "read it.")

ARRANGE_TEXT = {
    "braille": "Braille: this patient reads braille. This letter must be transcribed into braille "
               "by a person or service who can do it. The app does not make braille.",
    "interpreter": "Interpreter: this patient needs a spoken-language interpreter. Arrange one "
                   "for any call or visit, and ask whether the letter needs translating.",
    "sign_language": "Sign language: this patient needs a sign-language interpreter for any "
                     "visit. Do not rely on a phone call.",
}

_STYLE = """
body { font-family: Arial, Helvetica, sans-serif; color: #000; background: #fff; margin: 0; }
.page { max-width: 720px; margin: 24px auto; padding: 0 24px; line-height: 1.5; font-size: 12pt; }
.large .page { font-size: 18pt; line-height: 1.6; }
.easy p { margin: 0 0 0.9em; }
.from { text-align: right; margin-bottom: 2em; }
.to { margin-bottom: 2em; min-height: 4em; }
h1 { font-size: 1.4em; margin: 1em 0 0.6em; }
.screen-only { border: 2px solid #b00; padding: 12px 16px; margin: 16px auto; max-width: 720px;
  font-family: Arial, Helvetica, sans-serif; font-size: 11pt; background: #fff4f4; }
.screen-only h2 { font-size: 1.1em; margin: 0 0 6px; }
@media print { .screen-only { display: none; } .page { margin: 0 auto; } }
@page { margin: 20mm; }
"""


def version_for(needs: list[str]) -> dict[str, bool]:
    """Which version of the letter this patient gets: large print and/or easy read."""
    return {"large_print": "large_print" in needs, "easy_read": "easy_read" in needs}


def render(*, task: dict[str, Any], name: str, clinic: str, language: str = "") -> str:
    """The letter as one HTML page. `task` is a contact task with its needs (get_fallback)."""
    if task["notice_kind"] not in WORDING:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["notice_kind"])
    heading, standard, easy = WORDING[task["notice_kind"]]
    needs = list(task["needs"]["needs"])
    version = version_for(needs)
    clinic_html = escape(clinic or "your clinic")
    paragraphs = easy if version["easy_read"] else standard
    body = "".join(f"<p>{escape(p).replace('{clinic}', clinic_html)}</p>" for p in paragraphs)
    closing = CLOSING_EASY if version["easy_read"] else CLOSING
    today = utc_now().strftime("%d %B %Y").lstrip("0")
    greeting = f"Dear {escape(name)}," if name else "Dear patient,"

    notes = []
    for need in task.get("arrange") or []:
        line = ARRANGE_TEXT[need]
        if need in ("interpreter", "sign_language") and language:
            line += f" Language: {language}."
        notes.append(f"<li>{escape(line)}</li>")
    kind = ", ".join(k for k, on in (("large print", version["large_print"]),
                                      ("easy read", version["easy_read"])) if on) or "standard"
    screen = (
        '<div class="screen-only" role="note">'
        "<h2>For the clinic (not printed)</h2>"
        f"<p>This is the {escape(kind)} version. Add the patient's postal address before "
        "posting, then record \"Sent a letter\" on the task.</p>"
        + (f"<p><b>Needs a person to arrange:</b></p><ul>{''.join(notes)}</ul>" if notes else "")
        + "</div>")
    classes = " ".join(c for c, on in (("large", version["large_print"]),
                                         ("easy", version["easy_read"])) if on)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        f"<title>{escape(heading)}</title><style>{_STYLE}</style></head>"
        f'<body class="{classes}">{screen}<main class="page">'
        f'<div class="from">{clinic_html}<br>{escape(today)}</div>'
        f'<div class="to">{escape(name)}</div>'
        f"<h1>{escape(heading)}</h1><p>{greeting}</p>{body}<p>{escape(closing)}</p>"
        f"<p>From {clinic_html}</p></main></body></html>\n")


def make_letter(fallback_ref: str, organization_ref: str, *, name: str, clinic: str,
                by: str) -> tuple[str, dict[str, Any]]:
    """The letter for this clinic's contact task, and what it was. Audited every time it is made."""
    task = get_fallback(fallback_ref, organization_ref)
    html = render(task=task, name=name, clinic=clinic, language=task["needs"].get("language", ""))
    version = version_for(task["needs"]["needs"])
    record(actor_ref=by, action="comms.contact_letter_made", object_type="contact_fallback",
           object_ref=fallback_ref, outcome=AuditOutcome.ALLOWED,
           details={"person": task["person"], "kind": task["notice_kind"], **version,
                    "arrange": len(task["arrange"])})
    return html, {**version, "arrange": task["arrange"]}
