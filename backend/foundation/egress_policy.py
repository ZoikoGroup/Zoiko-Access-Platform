"""Policy as code for outbound network rules in the Terraform (GHE-18 A-06, DEV-686).

A rule that lets a resource send to the whole internet (0.0.0.0/0, ::/0, or Cloud Run's
"ALL_TRAFFIC") fails the check unless the same line says why it was approved:

    cidr_ipv4 = "0.0.0.0/0" # egress-approved: the containers call Stripe, email and partners

So a change that adds wide public egress cannot be merged without a written, reviewable reason on
that line. Routes (which only say where traffic goes) are not rules about what may leave, and are
not checked. scripts/check_egress.py runs this over deploy/ in CI.
"""
from __future__ import annotations

import re

APPROVAL = re.compile(r"#\s*egress-approved:\s*(?P<reason>.+)$")
MIN_REASON = 10                       # a reason, not a placeholder such as "ok" or "yes"
_WIDE = re.compile(r'"(0\.0\.0\.0/0|::/0)"')
_ALL_TRAFFIC = re.compile(r'\begress\s*=\s*"ALL_TRAFFIC"')
_RESOURCE = re.compile(r'resource\s+"(?P<type>[a-z0-9_]+)"\s+"[^"]+"\s*\{')
_EGRESS_BLOCK = re.compile(r"\begress\s*\{")


def _closing(text: str, start: int) -> int:
    """The index of the brace that closes the one at `start` (or the end of the text)."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return len(text)


def _approved(line: str) -> bool:
    found = APPROVAL.search(line)
    return bool(found and len(found.group("reason").strip()) >= MIN_REASON)


def _wide_lines(text: str, start: int, end: int) -> list[int]:
    """Offsets of the lines between start and end that name a wide-open address range."""
    return [m.start() for m in _WIDE.finditer(text, start, end)]


def scan_terraform(text: str) -> list[tuple[int, str]]:
    """(line number, problem) for each unapproved rule in this Terraform source that opens
    outbound traffic to the whole internet."""
    lines = text.split("\n")
    flagged: set[int] = set()

    def flag(offset: int) -> None:
        flagged.add(text.count("\n", 0, offset))

    for match in _RESOURCE.finditer(text):
        kind = match.group("type")
        start = match.end() - 1
        end = _closing(text, start)
        if kind in ("aws_vpc_security_group_egress_rule", "aws_security_group_rule"):
            body = text[start:end]
            if kind == "aws_security_group_rule" and not re.search(r'type\s*=\s*"egress"', body):
                continue
            for offset in _wide_lines(text, start, end):
                flag(offset)
        elif kind == "aws_security_group":
            for block in _EGRESS_BLOCK.finditer(text, start, end):
                for offset in _wide_lines(text, block.end() - 1, _closing(text, block.end() - 1)):
                    flag(offset)
        elif kind == "google_compute_firewall":
            if re.search(r'direction\s*=\s*"EGRESS"', text[start:end]):
                for offset in _wide_lines(text, start, end):
                    flag(offset)
    for match in _ALL_TRAFFIC.finditer(text):
        flag(match.start())

    return [(n + 1, "outbound traffic to the whole internet without an "
                    "'# egress-approved: <reason>' comment on this line")
            for n in sorted(flagged) if not _approved(lines[n])]
