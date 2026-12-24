"""The checks the build and release run (GHE-18 A-06, B-01, B-02, B-03; DEV-633)."""
import datetime as dt
import json
from pathlib import Path

from foundation import pipeline_checks as checks

ROOT = Path(__file__).resolve().parents[2]
TODAY = dt.date(2026, 12, 15)


def terraform(tmp_path, text):
    (tmp_path / "main.tf").write_text(text, encoding="utf-8")
    return checks.infrastructure_problems(tmp_path)


def test_the_real_infrastructure_passes_its_own_policy():
    assert checks.infrastructure_problems(ROOT / "deploy") == []


def test_every_protocol_to_the_internet_is_refused(tmp_path):
    found = terraform(tmp_path, '''
resource "aws_vpc_security_group_egress_rule" "out" {
  cidr_ipv4   = "0.0.0.0/0"
  ip_protocol = "-1"
}''')
    assert len(found) == 1 and "every protocol" in found[0]


def test_https_to_the_internet_needs_a_reason_written_beside_it(tmp_path):
    rule = '''
resource "aws_vpc_security_group_egress_rule" "out" {
  %s
  cidr_ipv4   = "0.0.0.0/0"
  ip_protocol = "tcp"
  from_port   = 443
  to_port     = 443
}'''
    assert "without saying why" in terraform(tmp_path, rule % "")[0]
    assert terraform(tmp_path, rule % "# approved: HTTPS to the partner addresses we allow") == []
    assert "without saying why" in terraform(tmp_path, rule % "# approved: ok")[0]   # too short


def test_another_port_to_the_internet_is_refused_even_with_a_reason(tmp_path):
    found = terraform(tmp_path, '''
resource "aws_vpc_security_group_egress_rule" "out" {
  # approved: this is a perfectly good reason to open it
  cidr_ipv4   = "0.0.0.0/0"
  ip_protocol = "tcp"
  from_port   = 22
  to_port     = 22
}''')
    assert "other than HTTPS" in found[0]


def test_an_open_ingress_rule_needs_an_approval(tmp_path):
    rule = '''
resource "aws_vpc_security_group_ingress_rule" "in" {
  %s
  cidr_ipv4   = "0.0.0.0/0"
  ip_protocol = "tcp"
  from_port   = 443
  to_port     = 443
}'''
    assert "open to the whole internet" in terraform(tmp_path, rule % "")[0]
    assert terraform(tmp_path, rule % "# approved: this is the public front door only") == []


def test_a_database_must_be_private_encrypted_and_protected(tmp_path):
    found = terraform(tmp_path, '''
resource "aws_db_instance" "main" {
  publicly_accessible = true
}''')
    assert len(found) == 3


def test_a_bucket_needs_its_public_access_block_and_a_tag_must_not_move(tmp_path):
    found = terraform(tmp_path, '''
resource "aws_s3_bucket" "files" {
}
resource "aws_ecr_repository" "app" {
  image_tag_mutability = "MUTABLE"
}''')
    assert any("no public access block" in f for f in found)
    assert any("can be moved" in f for f in found)


def test_a_policy_may_not_allow_every_action(tmp_path):
    found = terraform(tmp_path, '''
resource "aws_iam_role_policy" "p" {
  policy = jsonencode({ Statement = [{ Effect = "Allow", Action = "*", Resource = "*" }] })
}''')
    assert "every action" in found[0]


def bill(directory, name, parts=1):
    (directory / f"{name}.cdx.json").write_text(json.dumps(
        {"bomFormat": "CycloneDX", "specVersion": "1.5", "components": [{"name": "x"}] * parts}))


def test_a_release_needs_a_bill_of_materials_for_the_server_and_each_app(tmp_path):
    for name in checks.APPS[:-1]:
        bill(tmp_path, name)
    assert checks.sbom_problems(tmp_path) == ["partners.cdx.json: no software bill of materials"]
    bill(tmp_path, "partners", parts=0)
    assert "lists no parts" in checks.sbom_problems(tmp_path)[0]
    bill(tmp_path, "partners")
    assert checks.sbom_problems(tmp_path) == []
    (tmp_path / "patient.cdx.json").write_text("{not json")
    assert "cannot be read" in checks.sbom_problems(tmp_path)[0]
    assert "the image: no software" in checks.sbom_problems(tmp_path, tmp_path / "none")[-1]


DIGEST = "sha256:" + "a" * 64


def test_an_image_is_released_by_its_digest_from_our_registry_only():
    registry = "1234.dkr.ecr.eu-west-2.amazonaws.com"
    assert checks.image_problems(f"{registry}/zoiko-app@{DIGEST}", registry) == []
    app = f"{registry}/zoiko-app"
    movable = (f"{app}:latest", f"{app}:1.4", "", f"{registry}/a@sha256:ab")
    for tag in movable:
        assert "digest" in checks.image_problems(tag, registry)[0], tag
    assert "registry" in checks.image_problems(f"docker.io/evil/app@{DIGEST}", registry)[0]
    assert "registry" in checks.image_problems(f"{registry}.evil.example/a@{DIGEST}", registry)[0]


def register(tmp_path, *entries):
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps({"credentials": list(entries)}))
    return path


def test_an_expired_deploy_credential_stops_the_release(tmp_path):
    old = {"name": "deploy role", "owner": "platform lead", "expires_on": "2026-12-14"}
    problems, warnings = checks.credential_problems(register(tmp_path, old), TODAY)
    assert problems == ["deploy role: expired on 2026-12-14"] and warnings == []


def test_a_credential_about_to_expire_warns_and_a_bad_record_fails(tmp_path):
    soon = {"name": "deploy role", "owner": "platform lead", "expires_on": "2026-12-20"}
    assert checks.credential_problems(register(tmp_path, soon), TODAY) == (
        [], ["deploy role: expires on 2026-12-20"])
    nameless = {"name": "", "owner": "", "expires_on": "2027-06-01"}
    assert len(checks.credential_problems(register(tmp_path, nameless), TODAY)[0]) == 1
    undated = {"name": "x", "owner": "y", "expires_on": "someday"}
    assert "no valid expiry" in checks.credential_problems(register(tmp_path, undated), TODAY)[0][0]


def test_an_empty_register_passes_until_a_release_asks_for_one(tmp_path):
    path = register(tmp_path)
    assert checks.credential_problems(path, TODAY) == ([], [])
    assert checks.credential_problems(path, TODAY, require_any=True)[0] != []
    assert checks.credential_problems(tmp_path / "missing.json", TODAY)[0] != []


def test_a_migration_task_must_ask_the_readiness_register_first(tmp_path):
    """GHE-18 F-05, H-10 (DEV-634): a deploy that migrates without the gate is refused."""
    bare = '''
resource "aws_ecs_task_definition" "migrate" {
  container_definitions = jsonencode([{ command = ["sh", "-c", "python manage.py migrate"] }])
}'''
    found = [f for f in terraform(tmp_path, bare) if "readiness register" in f]
    assert len(found) == 1
    late = bare.replace("python manage.py migrate",
                        "python manage.py migrate && python manage.py release_gate"
                        " && python manage.py pack_check")
    assert len(terraform(tmp_path, late)) == 1                     # asked, but only afterwards
    first = bare.replace("python manage.py migrate",
                         "python manage.py release_gate --release x && python manage.py migrate"
                         " && python manage.py pack_check")
    assert terraform(tmp_path, first) == []
    job = first.replace("aws_ecs_task_definition", "google_cloud_run_v2_job")
    assert terraform(tmp_path, job) == []
    assert "readiness register" in terraform(
        tmp_path, bare.replace("aws_ecs_task_definition", "google_cloud_run_v2_job"))[0]


def test_a_migration_task_must_check_the_signed_country_packs_afterwards(tmp_path):
    """GHE-18 A-01 (DEV-689): a region does not start on a pack changed after signing."""
    gated = '''
resource "aws_ecs_task_definition" "migrate" {
  container_definitions = jsonencode([{ command = ["sh", "-c",
    "python manage.py release_gate --release x && python manage.py migrate"] }])
}'''
    found = terraform(tmp_path, gated)
    assert len(found) == 1 and "country packs" in found[0]
    before = gated.replace("release_gate --release x && python manage.py migrate",
                           "release_gate --release x && python manage.py pack_check"
                           " && python manage.py migrate")
    assert len(terraform(tmp_path, before)) == 1                   # checked, but before migrating
    done = gated.replace('manage.py migrate"', 'manage.py migrate && python manage.py pack_check"')
    assert terraform(tmp_path, done) == []


def test_an_image_check_without_a_registry_says_so_instead_of_blaming_the_image():
    out = checks.image_problems(f"registry.example/zoiko-app@{DIGEST}", "")
    assert len(out) == 1 and "--registry" in out[0]
