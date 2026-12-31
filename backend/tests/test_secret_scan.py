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


# ------------------------------------------------------------------ before a commit (DEV-789)
@pytest.mark.parametrize("name, banned", [
    (".env", True), ("backend/.env.production", True), ("deploy/signing.pem", True),
    ("keys/release_private_key.txt", True), ("id_ed25519", True),
    ("ops/oncall_contacts.json", True),
    (".env.example", False), ("release_public.pem.pub", False), ("docs/ENV.md", False),
    ("frontend/src/Keyboard.tsx", False), ("deploy/launch_estimate.json", False),
])
def test_a_file_that_holds_secrets_by_nature_is_refused_by_name(name, banned):
    assert scan.forbidden_name(name) is banned


def _git(root, *args):
    import subprocess
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)  # noqa: S603, S607


@pytest.fixture
def repo(tmp_path):
    import shutil
    if shutil.which("git") is None:
        pytest.skip("git is not installed here")
    _git(tmp_path, "init", "-q")
    return tmp_path


def test_staged_content_is_scanned_and_only_the_name_and_line_are_reported(repo):
    token = "AKIA" + "IOSFODNN7EXAMPLE"                     # built here so this file holds none
    (repo / "app.py").write_text(f"x = 1\nkey = '{token}'\n", encoding="utf-8")
    (repo / "fine.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "app.py", "fine.py")
    found = scan.staged_problems(repo)
    assert found == ["app.py:2: looks like a cloud access key"]
    assert token not in found[0]


def test_a_secret_taken_out_after_staging_still_counts_until_it_is_restaged(repo):
    token = "AKIA" + "IOSFODNN7EXAMPLE"
    (repo / "app.py").write_text(f"key = '{token}'\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    (repo / "app.py").write_text("key = None\n", encoding="utf-8")        # working copy is clean
    assert scan.staged_problems(repo) == ["app.py:1: looks like a cloud access key"]
    _git(repo, "add", "app.py")
    assert scan.staged_problems(repo) == []


def test_a_staged_environment_file_is_refused_without_reading_it(repo):
    (repo / ".env").write_text("A=1\n", encoding="utf-8")
    _git(repo, "add", "-f", ".env")
    assert scan.staged_problems(repo) == [".env: this kind of file must not be committed"]


def test_nothing_staged_is_clean(repo):
    assert scan.staged_problems(repo) == []
