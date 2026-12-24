"""Test, demo and staging data must be visibly synthetic (GHE-15 A-09, DEV-473).

GHE-15 A-09: "Production data copied to synthetic staging -> Data scanner rejects and quarantines."
Seed scripts, fixtures and browser-robot data are copied into every development, demo and staging
system. If a real person's details were pasted into them, they would spread to all of those. So
synthetic data uses only reserved values, and anything else is a finding:

  email   only reserved domains: example.com/.org/.net, *.example, *.test, *.invalid, *.localhost
          (RFC 2606, RFC 6761), and Zoiko's own zoiko.example
  NHS no. a ten-digit number that passes the NHS check digit and does NOT start with 999 (the
          range NHS England keeps for testing)
  phone   UK numbers only from Ofcom's drama ranges (07700 900000-900999, 01632 960000-960999,
          020 7946 0000-0999 and the like)

`findings(text)` returns (line, kind) pairs, never the value itself, so the report does not repeat
what it found. `scripts/check_synthetic_data.py` scans the seed and robot files in CI.
"""
from __future__ import annotations

import gzip
import re
import shutil
from pathlib import Path

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
# Not inside a longer code: a hex digest or a cloud id ("Z0123456789ABC") is not an NHS number.
_DIGITS10 = re.compile(r"(?<![\w.])(\d{3})[ -]?(\d{3})[ -]?(\d{4})(?![\w.])")
_UK_PHONE = re.compile(r"(?<!\d)(?:\+44\s?|0)(\d[\d ]{8,12}\d)(?!\d)")
RESERVED_DOMAINS = ("example.com", "example.org", "example.net", "example.co.uk",
                    "example.org.uk", "zoiko.example")       # the .uk two by Nominet
RESERVED_SUFFIXES = (".example", ".test", ".invalid", ".localhost")
# Ofcom's ranges for drama and testing, as digits after the leading 0 / +44.
OFCOM_PREFIXES = ("7700900", "1632960", "1134960", "1144960", "1154960", "1164960", "1174960",
                  "1184960", "1214960", "1314960", "1414960", "1514960", "2079460", "2890180",
                  "2920180", "3069990", "8081570", "9098790")


def reserved_domain(domain: str) -> bool:
    d = domain.lower().rstrip(".")
    return d in RESERVED_DOMAINS or d.endswith(RESERVED_SUFFIXES) or any(
        d.endswith("." + r) for r in RESERVED_DOMAINS)


def nhs_check_digit_ok(number: str) -> bool:
    if len(number) != 10 or not number.isdigit():
        return False
    total = sum(int(d) * w for d, w in zip(number[:9], range(10, 1, -1), strict=True))
    check = 11 - total % 11
    check = 0 if check == 11 else check
    return check != 10 and check == int(number[9])


def findings(text: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for n, line in enumerate(text.splitlines(), start=1):
        for m in _EMAIL.finditer(line):
            if not reserved_domain(m.group(1)):
                found.append((n, "email address on a real domain"))
        for m in _DIGITS10.finditer(line):
            number = "".join(m.groups())
            if nhs_check_digit_ok(number) and not number.startswith("999"):
                found.append((n, "NHS number outside the 999 test range"))
        for m in _UK_PHONE.finditer(line):
            digits = m.group(1).replace(" ", "")
            if len(digits) in (9, 10) and not digits.startswith(OFCOM_PREFIXES):
                found.append((n, "UK phone number outside Ofcom's drama ranges"))
    return found


# ---- a copy of data headed for staging (A-09, DEV-758) -------------------------------------
class CopyVerdict:
    """What scanning a data copy found. Lines and kinds only, never a value."""

    def __init__(self, path: Path, found: list[tuple[int, str]], unreadable: str = "") -> None:
        self.path, self.found, self.unreadable = path, found, unreadable

    @property
    def clean(self) -> bool:
        return not self.found and not self.unreadable


def scan_copy(path: Path) -> CopyVerdict:
    """Scan a text export (SQL, CSV, JSON, optionally gzipped). Anything it cannot read as text,
    such as a pg_dump custom-format archive, is NOT passed: a copy nobody could check is refused."""
    try:
        head = path.open("rb").read(5)
        opener = gzip.open if head[:2] == b"\x1f\x8b" else open
        with opener(path, "rt", encoding="utf-8", errors="strict") as fh:
            if fh.read(5) == "PGDMP":
                return CopyVerdict(path, [], "a binary database archive cannot be scanned")
            fh.seek(0)
            found: list[tuple[int, str]] = []
            for n, line in enumerate(fh, start=1):
                found += [(n, kind) for _, kind in findings(line)]
        return CopyVerdict(path, found)
    except (UnicodeDecodeError, OSError, EOFError) as exc:
        return CopyVerdict(path, [], f"could not be read as text ({type(exc).__name__})")


def quarantine(verdict: CopyVerdict, folder: Path) -> Path:
    """Move a refused copy into the quarantine folder, with a note of what stopped it (lines and
    kinds only). Never overwrites: a second copy of the same name gets a number."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / verdict.path.name
    n = 1
    while target.exists():
        target = folder / f"{verdict.path.name}.{n}"
        n += 1
    shutil.move(str(verdict.path), target)
    lines = [f"line {n}: {kind}" for n, kind in verdict.found[:200]]
    if verdict.unreadable:
        lines.append(verdict.unreadable)
    Path(str(target) + ".refused.txt").write_text(
        f"Refused for staging: {len(verdict.found)} finding(s)\n" + "\n".join(lines) + "\n",
        encoding="utf-8")
    return target
