#!/usr/bin/env python3
"""APIMon license generator — private commercial tool, never shipped to customers.

Generate an Ed25519 keypair once, keep the private key offline, and embed only the
public key in the product (APIMON_LICENSE_PUBLIC_KEY or APIMON_LICENSE_PUBLIC_KEY in .env).

Examples:
    python license_gen.py keygen --private-key-out license_private.key --public-key-out license_public.key
    python license_gen.py issue --private-key license_private.key --customer "Acme Corp" --email ops@acme.com \
        --plan pro --out acme.license
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

LICENSE_PREFIX = "APIMON1"

PLANS: dict[str, dict[str, Any]] = {
    "starter": {
        "max_projects": 1,
        "max_endpoints": 50,
        "max_sdk_apps": 1,
        "retention_days": 14,
        "features": {"white_label": False, "api_access": False, "sso": False, "priority_support": False},
    },
    "pro": {
        "max_projects": 5,
        "max_endpoints": 500,
        "max_sdk_apps": 5,
        "retention_days": 90,
        "features": {"white_label": True, "api_access": True, "sso": False, "priority_support": False},
    },
    "business": {
        "max_projects": -1,
        "max_endpoints": -1,
        "max_sdk_apps": -1,
        "retention_days": 365,
        "features": {"white_label": True, "api_access": True, "sso": True, "priority_support": True},
    },
}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64url(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def generate_keypair() -> tuple[Ed25519PrivateKey, str]:
    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key()
    raw = public_key.public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    return private_key, base64.b64encode(raw).decode("ascii")


def load_private_key(value: str) -> Ed25519PrivateKey:
    """Load a raw base64 32-byte private key or a PEM PKCS8 Ed25519 key."""
    text = value.strip()
    if text.startswith("-----BEGIN"):
        loaded = serialization.load_pem_private_key(text.encode("ascii"), password=None)
        if not isinstance(loaded, Ed25519PrivateKey):
            raise ValueError("Private key must be Ed25519")
        return loaded
    raw = base64.b64decode(text + "=" * (-len(text) % 4))
    return Ed25519PrivateKey.from_private_bytes(raw)


def private_key_to_string(private_key: Ed25519PrivateKey) -> str:
    raw = private_key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return base64.b64encode(raw).decode("ascii")


def load_public_key(value: str) -> Ed25519PublicKey:
    text = value.strip()
    if text.startswith("-----BEGIN"):
        loaded = serialization.load_pem_public_key(text.encode("ascii"))
        if not isinstance(loaded, Ed25519PublicKey):
            raise ValueError("Public key must be Ed25519")
        return loaded
    raw = base64.b64decode(text + "=" * (-len(text) % 4))
    return Ed25519PublicKey.from_public_bytes(raw)


def canonical_payload(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign_payload(payload: dict[str, Any], private_key: Ed25519PrivateKey) -> str:
    encoded = canonical_payload(payload)
    signature = private_key.sign(encoded)
    return f"{LICENSE_PREFIX}.{_b64url(encoded)}.{_b64url(signature)}"


def build_payload(
    *,
    customer_name: str,
    customer_email: str,
    plan: str,
    max_projects: int | None = None,
    max_endpoints: int | None = None,
    max_sdk_apps: int | None = None,
    retention_days: int | None = None,
    features: dict[str, bool] | None = None,
    issued_at: str | None = None,
    support_expires_at: str | None = None,
) -> dict[str, Any]:
    if plan not in PLANS:
        raise ValueError(f"Unknown plan {plan!r}. Choose starter, pro, or business.")
    defaults = PLANS[plan]
    merged_features = {key: bool(value) for key, value in defaults["features"].items()}
    for key, value in (features or {}).items():
        if key not in merged_features:
            raise ValueError(f"Unknown feature flag: {key}")
        merged_features[key] = bool(value)
    return {
        "v": 1,
        "license_id": str(uuid.uuid4()),
        "customer_name": customer_name,
        "customer_email": customer_email,
        "plan": plan,
        "max_projects": int(defaults["max_projects"] if max_projects is None else max_projects),
        "max_endpoints": int(defaults["max_endpoints"] if max_endpoints is None else max_endpoints),
        "max_sdk_apps": int(defaults["max_sdk_apps"] if max_sdk_apps is None else max_sdk_apps),
        "retention_days": int(defaults["retention_days"] if retention_days is None else retention_days),
        "features": merged_features,
        "issued_at": issued_at or date.today().isoformat(),
        "support_expires_at": support_expires_at,
    }


def verify_license(license_text: str, public_key_value: str) -> dict[str, Any]:
    parts = "".join(license_text.split()).split(".")
    if len(parts) != 3 or parts[0] != LICENSE_PREFIX:
        raise ValueError("Invalid license format")
    payload_bytes = _unb64url(parts[1])
    signature = _unb64url(parts[2])
    load_public_key(public_key_value).verify(signature, payload_bytes)
    return json.loads(payload_bytes.decode("utf-8"))


def _parse_features(raw: str | None) -> dict[str, bool] | None:
    if not raw:
        return None
    result: dict[str, bool] = {}
    for item in raw.split(","):
        token = item.strip()
        if not token:
            continue
        if token.startswith("-"):
            result[token[1:]] = False
        else:
            result[token.lstrip("+")] = True
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="APIMon offline license generator")
    sub = parser.add_subparsers(dest="command", required=True)

    keygen = sub.add_parser("keygen", help="Generate an Ed25519 signing keypair")
    keygen.add_argument("--private-key-out", required=True)
    keygen.add_argument("--public-key-out", required=True)
    keygen.add_argument("--force", action="store_true")

    issue = sub.add_parser("issue", help="Issue a signed license key")
    issue.add_argument("--private-key", required=True, help="Path to private key file")
    issue.add_argument("--out", required=True, help="Output license file")
    issue.add_argument("--customer", required=True)
    issue.add_argument("--email", required=True)
    issue.add_argument("--plan", required=True, choices=sorted(PLANS))
    issue.add_argument("--projects", type=int, default=None)
    issue.add_argument("--endpoints", type=int, default=None)
    issue.add_argument("--sdk-apps", type=int, default=None)
    issue.add_argument("--retention-days", type=int, default=None)
    issue.add_argument("--features", default=None, help="Comma list, e.g. white_label,api_access,sso,priority_support; prefix with - to disable")
    issue.add_argument("--issued", default=None, help="Issue date YYYY-MM-DD (default today)")
    issue.add_argument("--support-until", default=None, help="Optional support/update expiry YYYY-MM-DD")

    verify = sub.add_parser("verify", help="Verify a license file locally")
    verify.add_argument("--public-key", required=True)
    verify.add_argument("--license", required=True)

    args = parser.parse_args(argv)
    if args.command == "keygen":
        private_key, public_key = generate_keypair()
        private_path, public_path = Path(args.private_key_out), Path(args.public_key_out)
        if (private_path.exists() or public_path.exists()) and not args.force:
            print("Refusing to overwrite existing key files without --force", file=sys.stderr)
            return 1
        private_path.write_text(private_key_to_string(private_key), encoding="utf-8")
        try:
            os.chmod(private_path, 0o600)
        except OSError:
            pass
        public_path.write_text(public_key, encoding="utf-8")
        print(f"Private key written to {private_path} (keep offline, never commit or ship)")
        print(f"Public key written to {public_path}")
        print("Set this on the APIMon server: APIMON_LICENSE_PUBLIC_KEY=" + public_key)
        return 0
    if args.command == "issue":
        private_key = load_private_key(Path(args.private_key).read_text(encoding="utf-8"))
        payload = build_payload(
            customer_name=args.customer,
            customer_email=args.email,
            plan=args.plan,
            max_projects=args.projects,
            max_endpoints=args.endpoints,
            max_sdk_apps=args.sdk_apps,
            retention_days=args.retention_days,
            features=_parse_features(args.features),
            issued_at=args.issued,
            support_expires_at=args.support_until,
        )
        key = sign_payload(payload, private_key)
        Path(args.out).write_text(key + "\n", encoding="utf-8")
        print(f"License issued for {args.customer} ({args.plan}): {args.out}")
        print(f"License ID: {payload['license_id']}")
        return 0
    if args.command == "verify":
        public_value = Path(args.public_key).read_text(encoding="utf-8") if Path(args.public_key).exists() else args.public_key
        payload = verify_license(Path(args.license).read_text(encoding="utf-8"), public_value)
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
