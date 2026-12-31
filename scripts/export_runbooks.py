"""Write every runbook, and the on-call contacts, into ONE plain-text file to keep offline
(GHE-18 G-05, DEV-700).

Usage, from the repository root:
    python scripts/export_runbooks.py [--contacts FILE] [--out FILE]

The contacts file is the team's own and stays outside the repository; it is copied in as given.
The output names the date and the commit it was made from. Exit 1 when a runbook the README lists
is missing, or the contacts file named does not exist.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from foundation import offline_copies  # noqa: E402

RUNBOOKS = ROOT / "docs" / "runbooks"
LISTED = re.compile(r"\]\((\d\d-[a-z0-9-]+\.md)\)")


def commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, check=True,
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def build(contacts: Path | None = None, *, runbooks: Path = RUNBOOKS, made: str = "",
          at: dt.date | None = None) -> str:
    """The offline text. Raises FileNotFoundError for a listed runbook or a named contacts file
    that is not there."""
    readme = (runbooks / "README.md").read_text(encoding="utf-8")
    names = list(dict.fromkeys(LISTED.findall(readme)))
    fingerprint = offline_copies.runbook_fingerprint(runbooks)
    parts = [f"ZOIKO RUNBOOKS, OFFLINE COPY\nMade {at or dt.date.today()} from commit "
             f"{made or commit()}.\nRunbook fingerprint: {fingerprint} (record it in "
             f"deploy/runbook_copies.json when you confirm you hold this copy).\n"
             f"Print it or keep it on your own machine; make a new one after any change.\n"]
    if contacts is not None:
        parts.append("ON-CALL CONTACTS (kept outside the repository)\n"
                     + contacts.read_text(encoding="utf-8").strip() + "\n")
    parts.append(readme.strip() + "\n")
    for name in names:
        parts.append("=" * 72 + f"\n{name}\n" + "=" * 72 + "\n"
                     + (runbooks / name).read_text(encoding="utf-8").strip() + "\n")
    return "\n".join(parts)


def main() -> int:
    ask = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ask.add_argument("--contacts", type=Path)
    ask.add_argument("--out", type=Path, default=Path("zoiko-runbooks-offline.txt"))
    args = ask.parse_args()
    try:
        text = build(args.contacts)
    except FileNotFoundError as gone:
        print(f"missing: {gone.filename}")
        return 1
    args.out.write_text(text, encoding="utf-8")
    print(f"wrote {args.out} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
