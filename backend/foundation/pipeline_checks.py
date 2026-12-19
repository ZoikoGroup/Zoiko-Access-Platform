"""Checks the build and release run before anything reaches a server (GHE-18 A-06, B-01, B-02,
B-03; DEV-633). Plain Python with no Django, so CI runs them from the scripts in `scripts/`.

* `infrastructure_problems(root)` reads the Terraform and returns what breaks the policy:
  nothing open to the whole internet, nothing sent to it on any port but HTTPS, storage and
  databases private and encrypted, tags that cannot be moved. A line that must break a rule says why
  in a `# approved: <reason>` comment on it or on the line above, and a reason is at least 20
  letters, so an exception is written down where a reviewer sees it.
* `sbom_problems(directory)` wants a software bill of materials for the server and each app.
* `image_problems(reference, registry)` wants an image named by its digest, from our registry.
* `credential_problems(path, today)` wants every deploy credential recorded with an owner and a date
  and none past it.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

APPS = ("backend", "operations", "patient", "platform", "clinician", "partners")
WARN_DAYS = 14
_BLOCK = re.compile(r'^\s*(resource|data)\s+"([^"]+)"\s+"([^"]+)"\s*\{', re.M)
_APPROVED = re.compile(r"#\s*approved:\s*(.{20,})")
_ANY = ("0.0.0.0/0", "::/0")
_DIGEST = re.compile(r"^[a-z0-9][a-z0-9./_-]*@sha256:[0-9a-f]{64}$")


@dataclass(frozen=True)
class Block:
    kind: str
    name: str
    path: str
    line: int
    body: str


def _blocks(path: Path) -> Iterator[Block]:
    text = path.read_text(encoding="utf-8")
    for match in _BLOCK.finditer(text):
        depth, i = 1, match.end()
        while i < len(text) and depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        yield Block(match[2], match[3], str(path), text.count("\n", 0, match.start()) + 1,
                    text[match.end():i - 1])


def _approved(body: str, needle: str) -> bool:
    """Does the line holding `needle`, or the line above it, carry an approval with a reason?"""
    lines = body.splitlines()
    for number, line in enumerate(lines):
        if needle in line and (_APPROVED.search(line)
                               or (number and _APPROVED.search(lines[number - 1]))):
            return True
    return False


def _value(body: str, key: str) -> str | None:
    found = re.search(rf'^\s*{key}\s*=\s*"?([^"\n#]+?)"?\s*(?:#.*)?$', body, re.M)
    return found[1].strip() if found else None


def _check_block(block: Block) -> list[str]:
    where, found = f"{block.path}:{block.line} {block.kind}.{block.name}", []
    body = block.body
    ingress = block.kind == "aws_vpc_security_group_ingress_rule" or (
        block.kind == "aws_security_group_rule" and _value(body, "type") == "ingress")
    if ingress:
        for cidr in _ANY:
            if cidr in body and not _approved(body, cidr):
                found.append(f"{where}: open to the whole internet ({cidr}) without an approval")
    if block.kind == "aws_vpc_security_group_egress_rule":
        wide = any(c in body for c in _ANY)
        if wide and _value(body, "ip_protocol") in ("-1", "all"):
            found.append(f"{where}: sends every protocol to the internet; allow HTTPS only")
        elif wide and not (_value(body, "ip_protocol") == "tcp"
                           and _value(body, "from_port") == "443"
                           and _value(body, "to_port") == "443"):
            found.append(f"{where}: sends something other than HTTPS to the internet")
        elif wide and not _approved(body, "cidr_ipv"):
            found.append(f"{where}: sends HTTPS to the internet without saying why")
    if block.kind == "aws_db_instance":
        if _value(body, "storage_encrypted") != "true":
            found.append(f"{where}: the database is not encrypted")
        if _value(body, "publicly_accessible") == "true":
            found.append(f"{where}: the database has a public address")
        if _value(body, "deletion_protection") != "true":
            found.append(f"{where}: the database can be deleted without a step in between")
    if (block.kind, block.name) in (("aws_ecs_task_definition", "migrate"),
                                    ("google_cloud_run_v2_job", "migrate")):
        gate, migrate = body.find("release_gate"), body.find("manage.py migrate")
        if gate == -1 or (migrate != -1 and gate > migrate):
            found.append(f"{where}: migrates without first asking the readiness register "
                         "(python manage.py release_gate)")
        check = body.find("manage.py pack_check")
        if migrate != -1 and (check == -1 or check < migrate):
            found.append(f"{where}: does not check the signed country packs after migrating "
                         "(python manage.py pack_check; GHE-18 A-01)")
    if block.kind == "aws_ecr_repository":
        if _value(body, "image_tag_mutability") != "IMMUTABLE":
            found.append(f"{where}: a release tag can be moved to another image")
        if "scan_on_push" in body and _value(body, "scan_on_push") != "true":
            found.append(f"{where}: images are not scanned when pushed")
    if block.kind == "aws_s3_bucket_public_access_block":
        for flag in ("block_public_acls", "block_public_policy", "ignore_public_acls",
                     "restrict_public_buckets"):
            if _value(body, flag) == "false":
                found.append(f"{where}: {flag} is off")
    if re.search(r'Action\s*=\s*(\[\s*)?"\*"', body) and not _approved(body, '"*"'):
        found.append(f"{where}: allows every action without an approval")
    if re.search(r'Principal\s*=\s*"\*"', body) and "Condition" not in body \
            and not _approved(body, '"*"'):
        found.append(f"{where}: allows anyone without a condition")
    return found


def infrastructure_problems(root: Path) -> list[str]:
    """Everything in the `*.tf` files under `root` that breaks the policy above."""
    found: list[str] = []
    buckets: set[str] = set()
    guarded: set[str] = set()
    for path in sorted(root.rglob("*.tf")):
        for block in _blocks(path):
            found += _check_block(block)
            if block.kind == "aws_s3_bucket":
                buckets.add(block.name)
            if block.kind == "aws_s3_bucket_public_access_block":
                guarded.update(re.findall(r"aws_s3_bucket\.(\w+)", block.body))
    for name in sorted(buckets - guarded):
        found.append(f"aws_s3_bucket.{name}: has no public access block")
    return found


def sbom_problems(directory: Path, image: Path | None = None) -> list[str]:
    """A CycloneDX bill of materials, with parts listed, for the server and for each app."""
    found = []
    wanted = [(f"{name}.cdx.json", directory / f"{name}.cdx.json") for name in APPS]
    if image is not None:
        wanted.append(("the image", image))
    for label, path in wanted:
        if not path.is_file():
            found.append(f"{label}: no software bill of materials")
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            found.append(f"{label}: the software bill of materials cannot be read")
            continue
        if data.get("bomFormat") != "CycloneDX" or not data.get("specVersion"):
            found.append(f"{label}: not a CycloneDX software bill of materials")
        elif not data.get("components"):
            found.append(f"{label}: the software bill of materials lists no parts")
    return found


def image_problems(reference: str, registry: str) -> list[str]:
    """An image is released by its digest, from our own registry, never by a tag that can move."""
    if not _DIGEST.match(reference or ""):
        return ["the image is not named by its digest (repository@sha256:...)"]
    if not registry.strip():
        return ["no registry was given to check the image against (use --registry)"]
    if not reference.startswith(registry.rstrip("/") + "/"):
        return [f"the image is not from our registry ({registry})"]
    return []


def credential_problems(path: Path, today: dt.date, *, require_any: bool = False
                        ) -> tuple[list[str], list[str]]:
    """(problems, warnings) for the register of credentials the pipeline deploys with."""
    if not path.is_file():
        return ["there is no register of deploy credentials"], []
    entries = json.loads(path.read_text(encoding="utf-8")).get("credentials", [])
    problems: list[str] = []
    warnings: list[str] = []
    if require_any and not entries:
        problems.append("no deploy credential is recorded, so none can be shown to be in date")
    for entry in entries:
        name = str(entry.get("name", "")).strip()
        try:
            expires = dt.date.fromisoformat(str(entry.get("expires_on", "")))
        except ValueError:
            problems.append(f"{name or '(unnamed)'}: no valid expiry date")
            continue
        if not name or not str(entry.get("owner", "")).strip():
            problems.append(f"{name or '(unnamed)'}: needs a name and an owner")
        if expires < today:
            problems.append(f"{name}: expired on {expires.isoformat()}")
        elif (expires - today).days <= WARN_DAYS:
            warnings.append(f"{name}: expires on {expires.isoformat()}")
    return problems, warnings
