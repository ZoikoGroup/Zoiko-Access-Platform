"""Secrets committed to the repository (GHE-20 B-05, DEV-637).

The log filter (`log_redaction.py`) is the net for a secret that reaches a log. This is the check
that stops one reaching the repository, and so every build log, in the first place. It reads the
files git tracks and names the file and line of anything that has the shape of a real secret: a
cloud access key, a private key, a signed token, a Zoiko partner or webhook secret, a password set
to a literal value in a settings or environment file. It never prints the value.

A line is allowed when it says `# not-a-secret: <reason of at least 20 letters>` (or the same after
`//`), so an example in a document is read and approved in review, not skipped quietly.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

SHAPES: dict[str, re.Pattern[str]] = {
    "a cloud access key": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "a private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "a signed token": re.compile(
        r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
    "a partner or webhook secret": re.compile(r"\b(?:pcsec_|whsec_)[A-Za-z0-9_\-]{16,}"),
    "a password set to a literal value": re.compile(
        r"(?i)^\s*(?:export\s+)?[A-Z0-9_]*(?:PASSWORD|SECRET|API_KEY)[A-Z0-9_]*\s*=\s*"
        r"(?![\"']?(?:\$|<|\{|(?:changeme|example|test|dev|x+|your)(?![A-Za-z0-9])|\*+|\s*$))"
        r"[\"']?[^\s\"'#]{12,}"),
}
# The literal-password rule is for settings and environment files. Code names such variables all
# the time (a lookup, a model field), and the demo seed scripts set synthetic passwords on purpose.
_SETTINGS_FILES = (".env", ".yml", ".yaml", ".sh", ".cfg", ".ini", ".toml", ".example")
_LITERAL = "a password set to a literal value"
_APPROVED = re.compile(r"(?:#|//)\s*not-a-secret:\s*\S.{18,}")
SKIP_PARTS = ("node_modules/", "package-lock.json", "backend/tests/", "docs/schema/")
SKIP_SUFFIXES = (".png", ".jpg", ".ico", ".woff", ".woff2", ".pdf", ".lock", ".snapshot.json")
# These files hold the patterns themselves.
SELF = ("foundation/secret_scan.py", "foundation/log_redaction.py", "scripts/check_secrets.py")


def tracked_files(root: Path) -> list[Path]:
    """The files git tracks; every file under `root` (but .git and node_modules) when there is no
    git, as in a container that holds only a copy of the code."""
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"],  # noqa: S607 - git, found on the path
            cwd=root, capture_output=True, check=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        return [p for p in root.rglob("*")
                if p.is_file() and ".git" not in p.parts and "node_modules" not in p.parts]
    return [root / p for p in out.stdout.decode("utf-8", "replace").split("\0") if p]


def findings(text: str, name: str = "") -> list[tuple[int, str]]:
    """(line number, what it looks like) for every secret-shaped line, never the value. `name` is
    the file's name, because the literal-password rule reads only settings and environment files."""
    settings_file = name.endswith(_SETTINGS_FILES) or Path(name).name.startswith(".env")
    found: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if _APPROVED.search(line):
            continue
        for kind, shape in SHAPES.items():
            if kind == _LITERAL and not settings_file:
                continue
            if shape.search(line):
                found.append((number, kind))
                break
    return found


def _skipped(rel: str) -> bool:
    return (any(part in rel for part in SKIP_PARTS) or rel.endswith(SKIP_SUFFIXES)
            or rel.endswith(SELF))


def repository_problems(root: Path, files: list[Path] | None = None) -> list[str]:
    problems: list[str] = []
    for path in files if files is not None else tracked_files(root):
        rel = path.relative_to(root).as_posix()
        if _skipped(rel) or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        problems += [f"{rel}:{n}: looks like {kind}" for n, kind in findings(text, rel)]
    return problems


# Files that must never be committed, whatever they hold (DEV-789). Examples and templates are fine.
_NEVER_NAMES = re.compile(
    r"(?:^|/)(?:\.env(?:\.[\w.-]+)?|[^/]*\.(?:pem|p12|pfx|key)|id_(?:rsa|ed25519)"
    r"|[^/]*private[_-]?key[^/]*|oncall[_-]contacts[^/]*\.json)$", re.I)
_NEVER_OK = re.compile(r"\.(?:example|sample|template)$|\.pub$", re.I)


def forbidden_name(rel: str) -> bool:
    """A file name that holds secrets by nature: an environment file, a key or certificate, the
    on-call contacts file (DEV-700). A public key (.pub) or an example is allowed."""
    return bool(_NEVER_NAMES.search(rel)) and not _NEVER_OK.search(rel)


def staged_problems(root: Path) -> list[str]:
    """What is about to be committed (DEV-789): the STAGED content of each added or changed file,
    not the working copy, so a secret removed after staging still counts. Names only, never the
    value. Run by the pre-commit hook `scripts/install_hooks.py` sets up."""
    names = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM", "-z"],  # noqa: S607
        cwd=root, capture_output=True, check=True).stdout.decode("utf-8", "replace").split("\0")
    problems: list[str] = []
    for rel in (n for n in names if n):
        if forbidden_name(rel):
            problems.append(f"{rel}: this kind of file must not be committed")
            continue
        if _skipped(rel):
            continue
        shown = subprocess.run(  # noqa: S603 - git, with a file name that git itself listed
            ["git", "show", f":{rel}"],  # noqa: S607
            cwd=root, capture_output=True, check=False)
        if shown.returncode != 0:
            continue
        try:
            text = shown.stdout.decode("utf-8")
        except UnicodeDecodeError:
            continue
        problems += [f"{rel}:{n}: looks like {kind}" for n, kind in findings(text, rel)]
    return problems
