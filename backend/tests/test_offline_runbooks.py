"""One offline file with every runbook and the on-call contacts (GHE-18 G-05, DEV-700)."""
import datetime as dt
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "export_runbooks", ROOT / "scripts/export_runbooks.py")
assert SPEC is not None and SPEC.loader is not None
export = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(export)
DAY = dt.date(2026, 12, 18)


def test_every_runbook_the_readme_lists_is_in_the_offline_copy_in_order():
    text = export.build(made="abc1234", at=DAY)
    names = sorted(p.name for p in (ROOT / "docs/runbooks").glob("[0-9][0-9]-*.md"))
    assert len(names) >= 11
    spots = [text.index("=" * 72 + f"\n{name}\n") for name in names]
    assert spots == sorted(spots)
    assert "Made 2026-12-18 from commit abc1234" in text


def test_every_runbook_file_is_listed_in_the_readme_so_none_is_left_out_of_the_copy():
    listed = set(export.LISTED.findall((ROOT / "docs/runbooks/README.md").read_text("utf-8")))
    on_disk = {p.name for p in (ROOT / "docs/runbooks").glob("[0-9][0-9]-*.md")}
    assert listed == on_disk


def test_the_contacts_come_first_and_only_when_given(tmp_path):
    mine = tmp_path / "contacts.txt"
    mine.write_text("Cloud account owner: on-call phone 0000\n", encoding="utf-8")
    with_it = export.build(mine, made="x", at=DAY)
    assert "Cloud account owner: on-call phone 0000" in with_it
    assert with_it.index("ON-CALL CONTACTS") < with_it.index("# Runbooks")
    assert "ON-CALL CONTACTS" not in export.build(made="x", at=DAY)


def test_a_missing_contacts_file_or_runbook_is_an_error_not_a_quiet_gap(tmp_path):
    with pytest.raises(FileNotFoundError):
        export.build(tmp_path / "nope.txt", made="x", at=DAY)
    (tmp_path / "README.md").write_text("[a](01-a.md)", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        export.build(runbooks=tmp_path, made="x", at=DAY)


def test_the_cloud_console_runbook_says_where_the_offline_copy_comes_from():
    text = (ROOT / "docs/runbooks/11-cloud-console-down.md").read_text("utf-8")
    assert "scripts/export_runbooks.py" in text and "outside the repository" in text
