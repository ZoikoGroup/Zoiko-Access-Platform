"""How strongly two patients' details agree (GHE-06 AT-10, DEV-621). Every weight and threshold is
here and nowhere else.

The score is Fellegi-Sunter style: for each detail, `m` is how often it agrees when the two records
ARE the same person, `u` how often it agrees by chance when they are not. Agreeing adds
log2(m / u), disagreeing adds log2((1 - m) / (1 - u)), which is below zero, and a detail one side
does not have adds nothing. The total is in bits: each extra bit doubles the odds of a match.

The score only orders and explains. It never links, merges or confirms anything: only both
organizations saying "same" does that, and one "not the same" wins over any score.
"""
from __future__ import annotations

import math
from typing import Any

# detail: (m, u). Chance agreement `u` is a rough population figure, not measured on our data.
WEIGHTS: dict[str, tuple[float, float]] = {
    "birth_date": (0.97, 0.0003),     # about 1 in 3,650 people share a date of birth
    "surname": (0.95, 0.01),
    "given_name": (0.90, 0.02),
    "phone": (0.80, 0.0001),
    "postcode": (0.85, 0.001),
    "email": (0.75, 0.0001),
}
FIELDS = tuple(WEIGHTS)

# Below this, a pair is not suggested at all, even with the same date of birth and surname.
SUGGEST_AT = 10.0
# How the score is described to the reviewer. Highest first.
BANDS: tuple[tuple[float, str], ...] = ((30.0, "strong"), (18.0, "possible"), (SUGGEST_AT, "weak"))

AGREE, DISAGREE, UNKNOWN = "agree", "disagree", "unknown"


def weight(field: str, outcome: str) -> float:
    m, u = WEIGHTS[field]
    if outcome == AGREE:
        return math.log2(m / u)
    if outcome == DISAGREE:
        return math.log2((1 - m) / (1 - u))
    return 0.0


def band(total: float) -> str:
    for floor, name in BANDS:
        if total >= floor:
            return name
    return "below"


def score(comparison: dict[str, str]) -> dict[str, Any]:
    """The score of one comparison ({detail: agree | disagree | unknown}), with one reason per
    detail so the reviewer sees exactly what made it."""
    reasons: list[dict[str, Any]] = []
    for field in FIELDS:
        outcome = comparison.get(field, UNKNOWN)
        if outcome not in (AGREE, DISAGREE):
            outcome = UNKNOWN
        reasons.append({"field": field, "outcome": outcome,
                        "weight": round(weight(field, outcome), 1)})
    total = round(sum(weight(r["field"], r["outcome"]) for r in reasons), 1)
    return {"total": total, "band": band(total), "reasons": reasons}


def from_factors(factors: list[str]) -> dict[str, str]:
    """A comparison for a case opened before scores existed: what was recorded as equal agrees,
    the rest is not known."""
    return {f: AGREE for f in factors if f in WEIGHTS}
