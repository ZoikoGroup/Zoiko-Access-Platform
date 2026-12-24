"""The register of who holds a current offline runbook copy (GHE-18 G-05, DEV-760)."""
import datetime as dt
import json
from pathlib import Path

from foundation import offline_copies as oc

ROOT = Path(__file__).resolve().parents[2]
TODAY = dt.date(2026, 12, 24)


def register(tmp_path, *holders):
    p = tmp_path / "copies.json"
    p.write_text(json.dumps({"holders": list(holders)}))
    return p


def holder(name, fp="abc", day="2026-12-20"):
    return {"holder": name, "fingerprint": fp, "confirmed_on": day}


def test_fingerprint_changes_when_a_runbook_changes(tmp_path):
    (tmp_path / "README.md").write_text("[a](01-a.md)\n")
    (tmp_path / "01-a.md").write_text("one")
    before = oc.runbook_fingerprint(tmp_path)
    assert before == oc.runbook_fingerprint(tmp_path) and len(before) == 12
    (tmp_path / "01-a.md").write_text("two")
    assert oc.runbook_fingerprint(tmp_path) != before


def test_two_current_holders_pass(tmp_path):
    p = register(tmp_path, holder("on-call A"), holder("on-call B"))
    assert oc.problems(p, "abc", TODAY, require=True) == ([], [])


def test_a_stale_copy_does_not_count(tmp_path):
    p = register(tmp_path, holder("A"), holder("B", fp="old"))
    found, _ = oc.problems(p, "abc", TODAY, require=True)
    assert any("B: holds an out-of-date copy" in f for f in found)
    assert any("only 1 on-call holder" in f for f in found)


def test_an_old_confirmation_fails_and_a_ageing_one_warns(tmp_path):
    p = register(tmp_path, holder("A", day="2026-09-01"), holder("B", day="2026-10-05"),
                 holder("C"))
    found, warn = oc.problems(p, "abc", TODAY, require=True)
    assert any(f.startswith("A: last confirmed") for f in found)
    assert any(w.startswith("B: confirmation is") for w in warn)


def test_nobody_recorded_is_fine_until_required(tmp_path):
    p = register(tmp_path)
    assert oc.problems(p, "abc", TODAY) == ([], [])
    assert oc.problems(p, "abc", TODAY, require=True)[0]
    assert oc.problems(tmp_path / "none.json", "abc", TODAY) == ([], [])
    assert oc.problems(tmp_path / "none.json", "abc", TODAY, require=True)[0]


def test_bad_entries_are_named(tmp_path):
    p = register(tmp_path, {"holder": "", "fingerprint": "abc", "confirmed_on": "2026-12-20"},
                 holder("X", day="soon"))
    found, _ = oc.problems(p, "abc", TODAY)
    assert "a holder has no name" in found and any("no valid confirmation date" in f for f in found)


def test_the_export_prints_the_fingerprint_the_register_expects():
    spec = oc.runbook_fingerprint(ROOT / "docs" / "runbooks")
    from importlib import util
    s = util.spec_from_file_location("export_runbooks", ROOT / "scripts/export_runbooks.py")
    assert s is not None and s.loader is not None
    mod = util.module_from_spec(s)
    s.loader.exec_module(mod)
    assert f"Runbook fingerprint: {spec}" in mod.build(made="x", at=TODAY)
