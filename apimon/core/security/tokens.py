from __future__ import annotations

import hashlib
import hmac
import secrets


def generate_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equals(left: str | None, right: str | None) -> bool:
    if left is None or right is None:
        return False
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def generate_api_key(prefix: str = "apm") -> tuple[str, str, str]:
    """Return (raw_key, display_prefix, key_hash)."""
    display_prefix = f"{prefix}_{secrets.token_hex(4)}"
    raw_key = f"{display_prefix}_{secrets.token_urlsafe(32)}"
    return raw_key, display_prefix, hash_token(raw_key)
