"""Schedule 2 and 3 controlled drugs, which Zoiko never carries to a pharmacy (DEV-405).

LEAD DECISION (30 Nov 2026): no controlled drugs in Schedules 2 and 3 of the Misuse of Drugs
Regulations 2001. They need rules Zoiko does not implement (total quantity in words and figures,
30-day validity, prescriber identifiers, register entries).

How the check works, and why it is TEMPORARY:
- by SUBSTANCE NAME: the medicine's name is compared, word by word, with the substances below.
  Product names carry the substance (for example "Morphine sulfate 10mg/5ml oral solution"), so a
  Schedule 2 or 3 product is refused whatever its strength or form;
- by CODE: `settings.CONTROLLED_DRUG_CODES` may list SNOMED CT / dm+d concept ids to refuse too.

The proper source is the controlled-drug category that dm+d publishes for every product. Until a
dm+d feed exists, the clinical safety lead should review this list (hazard register). A name that
is not on it is NOT proof that a medicine is uncontrolled; the prescriber stays responsible.
"""
from __future__ import annotations

import re

from django.conf import settings

SCHEDULE_2 = frozenset({
    "alfentanil", "amfetamine", "amphetamine", "cocaine", "dexamfetamine", "dexamphetamine",
    "diamorphine", "dipipanone", "fentanyl", "hydrocodone", "hydromorphone", "ketamine",
    "levorphanol", "lisdexamfetamine", "methadone", "methylphenidate", "morphine", "nabilone",
    "oxycodone", "papaveretum", "pethidine", "remifentanil", "secobarbital", "sufentanil",
    "tapentadol", "cannabis", "dronabinol",
})

SCHEDULE_3 = frozenset({
    "amobarbital", "benzfetamine", "buprenorphine", "butobarbital", "cathine", "diethylpropion",
    "flunitrazepam", "gabapentin", "mazindol", "meprobamate", "midazolam", "pentazocine",
    "pentobarbital", "phenobarbital", "phentermine", "pregabalin", "temazepam", "tramadol",
})

SUBSTANCES = SCHEDULE_2 | SCHEDULE_3
_WORD = re.compile(r"[a-z]+")


def is_controlled(*, name: str, code: str = "") -> bool:
    """True when this medicine is (or contains) a Schedule 2 or 3 controlled drug."""
    if code and code in set(getattr(settings, "CONTROLLED_DRUG_CODES", ()) or ()):
        return True
    return any(word in SUBSTANCES for word in _WORD.findall((name or "").lower()))
