"""The launch checklist lists every gap at once and agrees with the release gate (DEV-777)."""
import base64
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

from foundation import launch_readiness as lr
from foundation import offline_copies

ROOT = Path(__file__).resolve().parents[2]
TODAY = dt.date(2026, 12, 30)
KEY = base64.b64encode(bytes(range(32))).decode()


def by_name(items):
    return {i.name: i for i in items}


def test_the_repository_as_shipped_lists_what_the_team_must_fill_in(tmp_path):
    items = by_name(lr.checklist(ROOT, TODAY))
    assert not items["Launch estimate approved"].ready
    assert not items["Offline runbook copies"].ready
    assert not items["Deploy credentials"].ready
    assert not items["Release signing key"].ready
    assert not items["On-call contacts"].ready
    assert all(i.todo for i in items.values())


def test_a_filled_in_set_is_ready(tmp_path):
    root = tmp_path
    (root / "docs" / "runbooks").mkdir(parents=True)
    (root / "docs" / "runbooks" / "README.md").write_text("x", encoding="utf-8")
    deploy = root / "deploy"
    deploy.mkdir()
    estimate = json.loads((ROOT / "deploy/launch_estimate.json").read_text(encoding="utf-8"))
    estimate.update(approved_by="A. Person", approved_on="2026-12-20")
    (deploy / "launch_estimate.json").write_text(json.dumps(estimate), encoding="utf-8")
    fingerprint = offline_copies.runbook_fingerprint(root / "docs" / "runbooks")
    (deploy / "runbook_copies.json").write_text(json.dumps({"holders": [
        {"holder": "ops-a", "confirmed_on": "2026-12-25", "fingerprint": fingerprint},
        {"holder": "ops-b", "confirmed_on": "2026-12-25", "fingerprint": fingerprint}]}),
        encoding="utf-8")
    (deploy / "deploy_credentials.json").write_text(json.dumps({"credentials": [
        {"name": "deploy-uk", "owner": "ops-a", "expires_on": "2027-06-01", "scope": "regional",
         "region": "uk"}]}), encoding="utf-8")
    contacts = tmp_path / "contacts.txt"
    contacts.write_text("ops-a: see the card", encoding="utf-8")
    items = lr.checklist(root, TODAY, region="uk", public_key=KEY, contacts=contacts)
    assert [(i.name, i.problems) for i in items if not i.ready] == []


def test_a_bad_release_key_or_empty_contacts_is_not_ready(tmp_path):
    assert lr._public_key_problems("not base64!!")
    assert lr._public_key_problems(base64.b64encode(b"short").decode())
    assert lr._public_key_problems("") and not lr._public_key_problems(KEY)
    empty = tmp_path / "c.txt"
    empty.write_text("  ", encoding="utf-8")
    assert lr._contacts_problems(empty) and lr._contacts_problems(tmp_path / "none.txt")
    assert lr._contacts_problems(None)


def test_the_script_lists_every_gap_and_exits_1():
    run = subprocess.run([sys.executable, "scripts/launch_readiness.py"], cwd=ROOT,   # noqa: S603
                         capture_output=True, text=True, check=False)
    assert run.returncode == 1
    assert "[TO DO] Launch estimate approved" in run.stdout and "what to do:" in run.stdout
    assert "launch readiness:" in run.stdout and KEY not in run.stdout
