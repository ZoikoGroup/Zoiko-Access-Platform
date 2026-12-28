"""A secret committed to the repository fails the build (GHE-20 B-05, DEV-637)."""
from pathlib import Path

import pytest

from foundation import secret_scan as scan

ROOT = Path(__file__).resolve().parents[2]


def test_the_repository_holds_nothing_shaped_like_a_secret():
    assert scan.repository_problems(ROOT) == []


@pytest.mark.parametrize("text, kind", [
    ("key = AKIAIOSFODNN7EXAMPLE", "cloud access key"),
    ("-----BEGIN OPENSSH PRIVATE KEY-----", "private key"),
    ("t = eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9",
     "signed token"),
    ("secret: whsec_AbCdEfGh1234567890abcd", "webhook secret"),
])
def test_each_secret_shape_is_found_and_named_without_its_value(text, kind):
    (line, found), = scan.findings(text)
    assert line == 1 and kind in found
    assert "AKIA" not in found and "eyJ" not in found


def test_a_literal_password_is_found_in_a_settings_file_only():
    text = "DATABASE_PASSWORD=Sup3rS3cretValue99\n"
    assert scan.findings(text, "deploy/app.env")
    assert scan.findings(text, "docker-compose.yml")
    assert scan.findings(text, "backend/modules/x.py") == []       # code names these all the time


@pytest.mark.parametrize("text", [
    "DATABASE_PASSWORD=${DB_PASSWORD}", "DATABASE_PASSWORD=<set in secrets manager>",
    "DJANGO_SECRET_KEY=changeme-in-production", "POSTGRES_PASSWORD=dev-only-password-here",
    "# a plain comment about a password", "API_KEY=",
])
def test_a_reference_a_placeholder_or_a_comment_is_not_a_secret(text):
    assert scan.findings(text, "deploy/app.env") == []


def test_an_approved_example_needs_a_written_reason():
    example = "key = AKIAIOSFODNN7EXAMPLE"
    assert scan.findings(example + "  # not-a-secret: the cloud provider's own documented example")\
        == []
    assert scan.findings(example + "  # not-a-secret: ok")                # too short to be a reason


def test_the_check_reads_files_and_reports_where(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\nk = 'AKIAIOSFODNN7EXAMPLE'\n", encoding="utf-8")
    (tmp_path / "ok.txt").write_text("nothing here\n", encoding="utf-8")
    found = scan.repository_problems(tmp_path, [tmp_path / "a.py", tmp_path / "ok.txt"])
    assert found == ["a.py:2: looks like a cloud access key"]


@pytest.mark.parametrize("text", [
    "DB_PASSWORD=xK93mQ7vLp2Rt8Zw", "API_KEY=devA1b2C3d4E5f6G7", "APP_SECRET=testing9Kq2Lm8Xz4"])
def test_a_real_looking_value_that_only_starts_like_a_placeholder_is_found(text):
    assert scan.findings(text, "deploy/app.env")
