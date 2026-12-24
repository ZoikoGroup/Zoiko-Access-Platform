"""Sign "this image, with these bills of materials" so the release gate can check it (GHE-18 B-03,
DEV-747).

Usage, from the repository root:
  python scripts/attest_release.py --generate-key
      prints a new release key pair: keep the PRIVATE one in the secret store of whoever releases,
      and give the PUBLIC one to the gate (ZOIKO_RELEASE_PUBLIC_KEY or --release-public-key).
  ZOIKO_RELEASE_SIGNING_KEY=<private, base64> python scripts/attest_release.py
        --sbom sbom/ --image-sbom image-sbom/image.cdx.json
        --image <registry>/<repository>@sha256:<digest> --out attestation.json

The attestation holds the image digest and the SHA-256 of each bill of materials, signed with
Ed25519. The gate refuses a release whose attestation is missing, not signed by our key, for another
image, or whose bills changed after signing. The private key never goes in the repository.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from foundation import pipeline_checks  # noqa: E402


def generate() -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    print("private (secret, never commit):", base64.b64encode(seed).decode())
    print("public (for the gate):         ", base64.b64encode(public).decode())


def main() -> int:
    ask = argparse.ArgumentParser()
    ask.add_argument("--generate-key", action="store_true")
    ask.add_argument("--sbom", type=Path)
    ask.add_argument("--image-sbom", type=Path)
    ask.add_argument("--image")
    ask.add_argument("--out", type=Path, default=Path("attestation.json"))
    args = ask.parse_args()
    if args.generate_key:
        generate()
        return 0
    seed = os.environ.get("ZOIKO_RELEASE_SIGNING_KEY", "").strip()
    if not seed or not args.sbom or not args.image:
        print("need ZOIKO_RELEASE_SIGNING_KEY, --sbom and --image (see the top of this file)")
        return 2
    problems = pipeline_checks.sbom_problems(args.sbom, args.image_sbom)
    if problems:
        for line in problems:
            print("problem:", line)
        print("not signed: a bill of materials is missing or empty")
        return 1
    attestation = pipeline_checks.make_attestation(seed, args.image, args.sbom, args.image_sbom)
    args.out.write_text(json.dumps(attestation, indent=2) + "\n", encoding="utf-8")
    print(f"signed {args.out} with key {attestation['key_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
