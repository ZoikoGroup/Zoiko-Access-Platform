"""Cross-customer totals never reveal a small group (GHE-18 E-09, GHE-04 AT-24, DEV-763).

A total split by country or customer type can name a single clinic's patients if one group is
tiny ("1 patient in country X"). Before such a table leaves the cell:

- a group with more than 0 but fewer than K people is HIDDEN (None);
- hidden groups taken together must also reach K: otherwise the smallest visible group is hidden
  as well (secondary suppression), so a hidden number cannot be worked out as total minus the rest;
- the grand total is shown only when what is hidden together reaches K (or nothing is hidden).

Zero stays zero: nobody is identified by an empty group. Pure functions, no database."""
from __future__ import annotations

K = 5


def protect(groups: dict[str, int], k: int = K) -> tuple[dict[str, int | None], int | None]:
    """(each group's count or None when hidden, the grand total or None when withheld)."""
    hidden = {name for name, n in groups.items() if 0 < n < k}
    if hidden:
        # Hidden together they must reach k, or the sum of the hidden ones is itself a small group.
        while sum(groups[name] for name in hidden) < k:
            rest = [name for name, n in groups.items() if n > 0 and name not in hidden]
            if not rest:
                break
            hidden.add(min(rest, key=lambda name: (groups[name], name)))
    shown = {name: (None if name in hidden else n) for name, n in groups.items()}
    hidden_sum = sum(groups[name] for name in hidden)
    total = None if hidden and hidden_sum < k else sum(groups.values())
    return shown, total
