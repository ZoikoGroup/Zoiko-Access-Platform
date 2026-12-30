"""One list of everything the team must still fill in or do before launch (GHE-18 B-01, B-03, G-05,
H-01; DEV-777). Plain Python with no Django. It only reads: the same registers the release gate
reads, so the two can never disagree, but here every gap is listed at once with what to do about
it, instead of stopping a release one problem at a time.

Never prints a secret: the release signing key is only checked for being a usable public key."""
from __future__ import annotations

import base64
import datetime as dt
from dataclasses import dataclass
from pathlib import Path

from . import burst_check, offline_copies, pipeline_checks


@dataclass(frozen=True)
class Item:
    name: str
    problems: list[str]
    todo: str

    @property
    def ready(self) -> bool:
        return not self.problems


def _public_key_problems(public_key: str) -> list[str]:
    if not public_key.strip():
        return ["no release public key is set (ZOIKO_RELEASE_PUBLIC_KEY)"]
    try:
        raw = base64.b64decode(public_key.strip(), validate=True)
    except ValueError:
        return ["the release public key is not valid base64"]
    return [] if len(raw) == 32 else ["the release public key is not a 32-byte Ed25519 key"]


def _contacts_problems(path: Path | None) -> list[str]:
    if path is None:
        return ["no on-call contacts file was named (--contacts)"]
    if not path.is_file():
        return [f"the on-call contacts file {path.name} is not there"]
    if not path.read_text(encoding="utf-8").strip():
        return [f"the on-call contacts file {path.name} is empty"]
    return []


def checklist(root: Path, today: dt.date, *, region: str = "", public_key: str = "",
              contacts: Path | None = None) -> list[Item]:
    """Every launch item with its problems (none means ready) and what to do."""
    deploy = root / "deploy"
    fingerprint = offline_copies.runbook_fingerprint(root / "docs" / "runbooks")
    copy_problems, _ = offline_copies.problems(
        deploy / "runbook_copies.json", fingerprint, today, require=True)
    credential_problems, _ = pipeline_checks.credential_problems(
        deploy / "deploy_credentials.json", today, require_any=True, region=region)
    return [
        Item("Launch estimate approved",
             burst_check.estimate_problems(deploy / "launch_estimate.json"),
             "Fill approved_by, approved_on and the real peak in deploy/launch_estimate.json."),
        Item("Offline runbook copies", copy_problems,
             "Run scripts/export_runbooks.py, give copies to two people and record each in "
             "deploy/runbook_copies.json."),
        Item("Deploy credentials", credential_problems,
             "List each credential, its owner and its expiry day in deploy/deploy_credentials.json "
             "(never the secret)."),
        Item("Infrastructure policy", pipeline_checks.infrastructure_problems(root / "deploy"),
             "Fix the infrastructure files named, then re-run."),
        Item("Release signing key", _public_key_problems(public_key),
             "Set ZOIKO_RELEASE_PUBLIC_KEY to the public half of the release key (the private half "
             "stays with the releaser)."),
        Item("On-call contacts", _contacts_problems(contacts),
             "Write the contacts file outside the repository and pass it with --contacts."),
    ]
