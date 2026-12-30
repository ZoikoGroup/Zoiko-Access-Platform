"""The checks the build and release run (GHE-18 A-06, B-01, B-02, B-03; DEV-633)."""
import datetime as dt
import json
from pathlib import Path

import pytest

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


# ------------------------------------------------------------------ B-03 (DEV-747): attestation
def attested_release(tmp_path):
    """A full set of bills, an image bill, and a key pair; returns what the gate is given."""
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    for name in checks.APPS:
        bill(tmp_path, name)
    (tmp_path / "image.cdx.json").write_text(json.dumps(
        {"bomFormat": "CycloneDX", "specVersion": "1.5", "components": [{"name": "x"}]}))
    key = Ed25519PrivateKey.generate()
    seed = base64.b64encode(key.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
        serialization.NoEncryption())).decode()
    public = base64.b64encode(key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    image = f"registry.example/zoiko@{DIGEST}"
    file = tmp_path / "attestation.json"
    file.write_text(json.dumps(checks.make_attestation(
        seed, image, tmp_path, tmp_path / "image.cdx.json")))
    return file, public, image, seed


def gate(tmp_path, file, public, image):
    return checks.attestation_problems(file, public, image, tmp_path, tmp_path / "image.cdx.json")


def test_a_release_with_the_signed_attestation_passes(tmp_path):
    file, public, image, _ = attested_release(tmp_path)
    assert gate(tmp_path, file, public, image) == []


def test_a_release_with_no_attestation_is_blocked(tmp_path):
    _, public, image, _ = attested_release(tmp_path)
    assert "no signed attestation" in gate(tmp_path, None, public, image)[0]
    assert "no signed attestation" in gate(tmp_path, tmp_path / "missing.json", public, image)[0]
    assert "no release public key" in gate(tmp_path, tmp_path / "attestation.json", "", image)[0]


def test_an_attestation_signed_by_another_key_is_blocked(tmp_path):
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    file, _, image, _ = attested_release(tmp_path)
    other = base64.b64encode(Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    assert "not valid" in gate(tmp_path, file, other, image)[0]


def test_an_attestation_for_another_image_or_a_changed_bill_is_blocked(tmp_path):
    file, public, image, _ = attested_release(tmp_path)
    other = f"registry.example/zoiko@sha256:{'b' * 64}"
    assert "another image" in gate(tmp_path, file, public, other)[0]
    bill(tmp_path, "patient", parts=2)                           # changed after it was signed
    assert gate(tmp_path, file, public, image) == [
        "patient.cdx.json: changed since it was attested"]


def test_an_edited_or_unreadable_attestation_is_blocked(tmp_path):
    file, public, image, _ = attested_release(tmp_path)
    data = json.loads(file.read_text())
    data["image"] = f"registry.example/zoiko@sha256:{'c' * 64}"          # edited after signing
    file.write_text(json.dumps(data))
    assert "not valid" in gate(tmp_path, file, public, image)[0]
    file.write_text("{not json")
    assert "cannot be read" in gate(tmp_path, file, public, image)[0]


def test_the_gate_script_requires_the_attestation_when_an_image_is_given(tmp_path):
    import subprocess
    import sys

    file, public, image, _ = attested_release(tmp_path)
    root = Path(__file__).resolve().parents[2]
    base = [sys.executable, str(root / "scripts" / "release_gate.py"), "--sbom", str(tmp_path),
            "--image-sbom", str(tmp_path / "image.cdx.json"), "--image", image,
            "--registry", "registry.example", "--credentials", str(tmp_path / "none.json")]
    without = subprocess.run(base, capture_output=True, text=True)  # noqa: S603
    assert "no signed attestation" in without.stdout and without.returncode == 1
    args = base + ["--attestation", str(file), "--release-public-key", public]
    full = subprocess.run(args, capture_output=True, text=True)  # noqa: S603
    assert "attestation" not in full.stdout.replace("problem: there is no register", "")


# ------------- a global deployer needs a delegated, time-limited grant for a region (A-05, DEV-771)
def global_cred(**delegation):
    grant = {"region": "uk", "granted_by": "platform lead", "granted_on": "2026-12-10",
             "expires_on": "2026-12-30", **delegation}
    return {"name": "global deployer", "owner": "platform lead", "expires_on": "2027-06-01",
            "scope": "global", "delegation": grant}


def region_problems(tmp_path, *entries, region="uk"):
    return checks.credential_problems(register(tmp_path, *entries), TODAY, region=region)[0]


def test_a_global_deployer_with_a_current_regional_grant_may_deploy(tmp_path):
    assert region_problems(tmp_path, global_cred()) == []


def test_a_global_deployer_with_no_grant_is_denied(tmp_path):
    bare = global_cred()
    del bare["delegation"]
    assert "no delegated, time-limited grant for uk" in region_problems(tmp_path, bare)[0]


@pytest.mark.parametrize(("change", "words"), [
    ({"region": "us"}, "not for uk"),
    ({"granted_by": ""}, "who granted"),
    ({"granted_on": "soon"}, "no valid start and end"),
    ({"expires_on": "2026-12-14"}, "ended on 2026-12-14"),
    ({"granted_on": "2026-10-01", "expires_on": "2026-12-30"}, "no more than 30 days"),
    ({"granted_on": "2026-12-20", "expires_on": "2026-12-25"}, "no more than 30 days"),
])
def test_a_grant_that_is_wrong_or_over_long_or_ended_is_denied(tmp_path, change, words):
    assert words in region_problems(tmp_path, global_cred(**change))[0]


def test_a_regional_credential_must_name_its_region_and_one_for_elsewhere_is_ignored(tmp_path):
    here = {"name": "uk role", "owner": "lead", "expires_on": "2027-06-01", "scope": "regional",
            "region": "uk"}
    elsewhere = {**here, "name": "us role", "region": "us"}
    nameless = {**here, "name": "no region role"}
    del nameless["region"]
    assert region_problems(tmp_path, here, elsewhere) == []
    assert "names no region" in region_problems(tmp_path, nameless)[0]


def test_a_credential_that_does_not_say_its_scope_is_refused_for_a_region(tmp_path):
    old = {"name": "deploy role", "owner": "lead", "expires_on": "2027-06-01"}
    assert "global or regional" in region_problems(tmp_path, old)[0]
    asked_for_none = checks.credential_problems(register(tmp_path, old), TODAY)
    assert asked_for_none == ([], [])                        # no region asked


def test_the_gate_script_takes_the_region():
    text = (ROOT / "scripts" / "release_gate.py").read_text(encoding="utf-8")
    assert "--region" in text and "region=args.region" in text


# ----------------- tasks start from a digest, never a tag, in both clouds (B-02, DEV-772)
def test_the_aws_tasks_start_from_a_digest_and_a_tag_is_refused_at_plan():
    app = (ROOT / "deploy/aws/app.tf").read_text(encoding="utf-8")
    assert "${var.image_digest}" in app and "${var.image_tag}" not in app
    variables = (ROOT / "deploy/aws/variables.tf").read_text(encoding="utf-8")
    block = variables[variables.index('variable "image_digest"'):]
    assert "sha256:[0-9a-f]{64}" in block and "not a tag" in block


def test_the_gcp_image_must_be_named_by_its_digest():
    variables = (ROOT / "deploy/gcp/variables.tf").read_text(encoding="utf-8")
    block = variables[variables.index('variable "image"'):]
    assert "@sha256:[0-9a-f]{64}" in block and "not by a tag" in block
    for example in ("deploy/aws/terraform.tfvars.example", "deploy/gcp/terraform.tfvars.example"):
        assert "sha256:" in (ROOT / example).read_text(encoding="utf-8")


def test_the_registry_still_refuses_a_tag_that_moves_and_the_example_digests_are_well_formed():
    import re
    assert 'image_tag_mutability = "IMMUTABLE"' in (ROOT / "deploy/aws/app.tf").read_text("utf-8")
    for example in ("deploy/aws/terraform.tfvars.example", "deploy/gcp/terraform.tfvars.example"):
        text = (ROOT / example).read_text(encoding="utf-8")
        assert re.search(r"sha256:[0-9a-f]{64}", text)
