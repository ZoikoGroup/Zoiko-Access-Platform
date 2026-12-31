"""Set up a local git hook that stops a secret being committed (DEV-789).

    python scripts/install_hooks.py            # install
    python scripts/install_hooks.py --remove   # take it out again

The hook runs `python scripts/check_secrets.py --staged` before every commit, on what is staged:
it refuses a file that holds a secret by nature (an environment file, a key, the on-call contacts
file) and any line shaped like a real secret. It prints the file and line, never the value. It
lives in `.git/hooks`, so it is yours alone and is never committed; CI's scan and gitleaks are
still the shared net. A line that is a deliberate example can say `# not-a-secret: <reason>`.
To skip it once, deliberately: `git commit --no-verify`."""
from __future__ import annotations

import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARK = "# zoiko-pre-commit-secret-scan"
HOOK = f"""#!/bin/sh
{MARK}
cd "$(git rev-parse --show-toplevel)" || exit 1
PY=python
command -v python >/dev/null 2>&1 || PY=python3
exec "$PY" scripts/check_secrets.py --staged
"""


def main() -> int:
    path = ROOT / ".git" / "hooks" / "pre-commit"
    if not path.parent.is_dir():
        print("no .git/hooks folder here: run this from a git checkout")
        return 1
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if "--remove" in sys.argv[1:]:
        if MARK in existing:
            path.unlink()
            print("removed the pre-commit secret scan")
        else:
            print("nothing of ours to remove")
        return 0
    if existing and MARK not in existing:
        print("there is already a pre-commit hook that is not ours; not touching it")
        return 1
    path.write_text(HOOK, encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print("installed: every commit now scans what is staged for secrets")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
