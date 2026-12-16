from __future__ import annotations

import json
from typing import Any

from apimon.core.errors import AppError
from apimon.core.security.crypto import SecretBox

AUTH_TYPES = {"none", "bearer", "api_key", "basic"}


def validate_and_encrypt_auth(
    box: SecretBox, auth_type: str, config: dict[str, Any] | None
) -> str | None:
    if auth_type not in AUTH_TYPES:
        raise AppError("invalid_auth_type", "Unsupported authentication type", status_code=422)
    if auth_type == "none":
        return None
    config = config or {}
    if auth_type == "bearer":
        if not str(config.get("token") or "").strip():
            raise AppError("invalid_auth_config", "Bearer authentication requires a token", status_code=422)
        normalized = {"token": str(config["token"])}
    elif auth_type == "api_key":
        value = str(config.get("value") or "").strip()
        if not value:
            raise AppError("invalid_auth_config", "API key authentication requires a value", status_code=422)
        location = str(config.get("in") or "header")
        if location not in {"header", "query"}:
            raise AppError("invalid_auth_config", "API key location must be header or query", status_code=422)
        normalized = {
            "in": location,
            "name": str(config.get("name") or ("X-API-Key" if location == "header" else "api_key")),
            "value": value,
        }
    else:  # basic
        username = str(config.get("username") or "")
        password = str(config.get("password") or "")
        if not username or not password:
            raise AppError("invalid_auth_config", "Basic authentication requires username and password", status_code=422)
        normalized = {"username": username, "password": password}
    return box.encrypt(json.dumps(normalized))


def decrypt_auth(box: SecretBox, encrypted: str | None) -> dict[str, Any] | None:
    if not encrypted:
        return None
    plaintext = box.decrypt(encrypted)
    if not plaintext:
        return None
    try:
        data = json.loads(plaintext)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None
