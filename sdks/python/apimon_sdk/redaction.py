from __future__ import annotations

import re
from typing import Any

SENSITIVE_KEY_PARTS = (
    "authorization",
    "cookie",
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "api-key",
    "credit_card",
    "card_number",
    "cardnumber",
    "cvv",
    "cvc",
    "ssn",
    "session",
    "private_key",
)

_CARD_PATTERN = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_BEARER_PATTERN = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")


def _is_sensitive(key: str) -> bool:
    lowered = key.lower()
    return any(part in lowered for part in SENSITIVE_KEY_PARTS)


def redact_value(value: Any) -> Any:
    if isinstance(value, dict):
        return redact_body(value)
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        redacted = _BEARER_PATTERN.sub("Bearer [REDACTED]", value)
        redacted = _CARD_PATTERN.sub("[REDACTED_CARD]", redacted)
        return redacted
    return value


def redact_headers(headers: dict[str, Any] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in (headers or {}).items():
        name = str(key)
        if _is_sensitive(name):
            result[name] = "[REDACTED]"
        else:
            result[name] = redact_value(str(value))
    return result


def redact_body(body: Any) -> Any:
    if isinstance(body, str):
        return redact_value(body)[:1000]
    if isinstance(body, (bytes, bytearray)):
        return redact_value(bytes(body[:1000]).decode("utf-8", errors="ignore"))
    if isinstance(body, list):
        return [redact_body(item) for item in body[:50]]
    if isinstance(body, dict):
        result: dict[str, Any] = {}
        for key, value in list(body.items())[:100]:
            name = str(key)
            if _is_sensitive(name):
                result[name] = "[REDACTED]"
            else:
                result[name] = redact_body(value)
        return result
    return body
