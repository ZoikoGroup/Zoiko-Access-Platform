"""GHE-22 T-15 (DEV-653): code that ships to a browser or phone carries no long-lived secret.

Zoiko Access has no separate SDK: the five web apps (and the shared code they import) ARE the
embedded clients, and anything in them reaches every device. This scans their source, public
files and build settings for what a long-lived production secret looks like: cloud and provider
keys, private keys, a secret-looking value assigned in code, and a VITE_ setting whose name says
it is secret (Vite puts every VITE_ value into the bundle). Sign-in tokens are short-lived and
come from the server at run time, so the apps never need one built in.

It needs the repository's frontend folder: CI checks the whole repository out. Inside the backend
container, which mounts only the backend, it is skipped."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
SCANNED = (".ts", ".tsx", ".js", ".jsx", ".json", ".html", ".css", ".webmanifest")
SKIPPED_DIRS = {"node_modules", "dist", "build", ".vite", "coverage"}

PATTERNS = {
    "aws_key": re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"),
    "private_key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    "provider_key": re.compile(r"\b(?:sk_live_|rk_live_|xox[bpas]-|ghp_|github_pat_|"
                               r"AIza)[0-9A-Za-z_\-]{16,}"),
    "assigned_secret": re.compile(
        r"""(?i)\b[\w]*(?:secret|api_?key|auth_?token|password|private_?key)[\w]*"""
        r"""\s*[:=]\s*["'`][A-Za-z0-9/+_\-=]{24,}["'`]"""),
    "secret_vite_setting": re.compile(r"\bVITE_[A-Z0-9_]*(?:SECRET|PRIVATE|PASSWORD|TOKEN)"
                                      r"[A-Z0-9_]*\b"),
}


def findings(text: str) -> list[str]:
    return [name for name, pattern in PATTERNS.items() if pattern.search(text)]


def shipped_files() -> list[Path]:
    out = []
    for path in FRONTEND.rglob("*"):
        if not path.is_file() or SKIPPED_DIRS & set(path.relative_to(FRONTEND).parts):
            continue
        if path.suffix in SCANNED or path.name.startswith(("vite.config", ".env")):
            out.append(path)
    return out


@pytest.mark.parametrize("sample,kind", [
    ("const k = 'AKIAABCDEFGHIJKLMNOP';", "aws_key"),
    ("-----BEGIN PRIVATE KEY-----", "private_key"),
    ("pay('sk_live_" + "a1b2c3d4e5f6g7h8i9j0')", "provider_key"),
    ('apiKey: "Zx81mQpL0vRt5nWb7yCd2eFg9hJk"', "assigned_secret"),
    ("import.meta.env.VITE_TWILIO_AUTH_TOKEN", "secret_vite_setting"),
])
def test_the_scanner_knows_a_secret_when_it_sees_one(sample, kind):
    assert kind in findings(sample)


@pytest.mark.parametrize("harmless", [
    "const password = form.password;",                       # a field, not a value
    'placeholder: "Your password"',
    "import.meta.env.VITE_API_BASE",
    "headers: { Authorization: `Bearer ${token}` }",         # a token from sign-in, at run time
])
def test_ordinary_code_is_not_mistaken_for_a_secret(harmless):
    assert findings(harmless) == []


@pytest.mark.skipif(not FRONTEND.is_dir(), reason="the frontend is not mounted here (CI has it)")
def test_no_app_that_ships_to_a_device_carries_a_long_lived_secret():
    files = shipped_files()
    assert len(files) > 50                                    # really scanned the apps
    found = {str(p.relative_to(FRONTEND)): hits
             for p in files if (hits := findings(p.read_text(encoding="utf-8", errors="ignore")))}
    assert found == {}
