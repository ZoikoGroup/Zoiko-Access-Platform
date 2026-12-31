"""A data copy headed for staging is scanned and quarantined when it holds real-looking details,
and the backup that never ran is alarmed for (GHE-18 A-09 and D-01, DEV-758)."""
import gzip
import re
import subprocess
import sys
from pathlib import Path

from foundation import synthetic_data

ROOT = Path(__file__).resolve().parents[2]


def test_a_clean_copy_passes(tmp_path):
    f = tmp_path / "ok.sql"
    f.write_text("insert into x values ('a@example.org', '07700 900123');\n")
    assert synthetic_data.scan_copy(f).clean


def test_a_copy_with_a_real_looking_address_is_refused_without_repeating_it(tmp_path):
    f = tmp_path / "bad.sql"
    f.write_text("ok\ninsert into x values ('someone.real@gmail.com');\n")
    v = synthetic_data.scan_copy(f)
    assert v.found == [(2, "email address on a real domain")]
    moved = synthetic_data.quarantine(v, tmp_path / "q")
    assert moved.exists() and not f.exists()
    note = Path(str(moved) + ".refused.txt").read_text()
    assert "line 2" in note and "gmail" not in note and "someone.real" not in note


def test_a_gzipped_copy_is_read_too(tmp_path):
    f = tmp_path / "bad.sql.gz"
    with gzip.open(f, "wt") as fh:
        fh.write("x@gmail.com\n")
    assert len(synthetic_data.scan_copy(f).found) == 1


def test_a_binary_archive_that_cannot_be_checked_is_refused(tmp_path):
    f = tmp_path / "db.dump"
    f.write_bytes(b"PGDMP\x01\x02\x03")
    v = synthetic_data.scan_copy(f)
    assert not v.clean and "cannot be scanned" in v.unreadable
    g = tmp_path / "other.bin"
    g.write_bytes(b"\xff\xfe\x00\x80\x81")
    assert not synthetic_data.scan_copy(g).clean


def test_quarantine_never_overwrites(tmp_path):
    for _ in range(2):
        f = tmp_path / "bad.sql"
        f.write_text("x@gmail.com\n")
        synthetic_data.quarantine(synthetic_data.scan_copy(f), tmp_path / "q")
    assert sorted(p.name for p in (tmp_path / "q").iterdir() if not p.name.endswith(".txt")) == [
        "bad.sql", "bad.sql.1"]


def test_the_script_exits_1_and_moves_a_bad_copy(tmp_path):
    good, bad = tmp_path / "good.csv", tmp_path / "bad.csv"
    good.write_text("a@example.com\n")
    bad.write_text("a@gmail.com\n")
    script = str(ROOT / "scripts" / "check_synthetic_data.py")
    run = subprocess.run([sys.executable, script,  # noqa: S603
                          "--copy", str(good), str(bad), "--quarantine", str(tmp_path / "q")],
                         capture_output=True, text=True, check=False)
    assert run.returncode == 1 and good.exists() and not bad.exists()
    assert "gmail" not in run.stdout


def test_a_missing_backup_has_an_alert_longer_than_the_backup_period():
    tf = (ROOT / "deploy" / "gcp" / "monitoring.tf").read_text()
    block = tf[tf.index('resource "google_monitoring_alert_policy" "backup_missing"'):]
    block = block[:block.index("\n}\n") + 3]
    assert "condition_absent" in block and "notification_channels" in block
    found = re.search(r'duration\s*=\s*"(\d+)s"', block)
    assert found is not None
    seconds = int(found.group(1))
    assert seconds >= 24 * 3600 + 3600                  # a daily backup plus some slack
    assert "backup_finished" in tf and '"google_logging_metric"' in tf
