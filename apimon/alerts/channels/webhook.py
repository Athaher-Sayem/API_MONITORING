from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from typing import Any

import httpx

from apimon.alerts.channels.base import AlertChannel, DeliveryResult
from apimon.alerts.channels.email import test_payload
from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox
from apimon.monitor.ssrf import SSRFError, validate_and_pin

_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][\w.]*)\s*\}\}")
_NUMERIC_FIELDS = {"status_code", "latency_ms", "count", "error_rate", "days_left"}


def _lookup(payload: dict[str, Any], path: str) -> Any:
    current: Any = payload
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def render_webhook_body(payload: dict[str, Any], template: str | None) -> bytes:
    if not template:
        return json.dumps(payload, separators=(",", ":"), sort_keys=True, default=str).encode("utf-8")

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        value = _lookup(payload, key)
        if value is None:
            return ""
        if key in _NUMERIC_FIELDS and isinstance(value, (int, float)):
            return str(value)
        # Escape for embedding inside a JSON string; plain templates still read naturally.
        return json.dumps(str(value), ensure_ascii=False)[1:-1]

    return _PLACEHOLDER.sub(replace, template).encode("utf-8")


def sign_webhook(body: bytes, secret: str, timestamp: str) -> str:
    message = f"{timestamp}.".encode() + body
    return "sha256=" + hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


class WebhookChannel(AlertChannel):
    channel_type = "webhook"

    async def send(
        self,
        config: dict[str, Any],
        payload: dict[str, Any],
        settings: Settings,
        secret_box: SecretBox | None = None,
        *,
        product_name: str = "APIMon",
    ) -> DeliveryResult:
        url = str(config.get("url") or "").strip()
        if not url:
            return DeliveryResult(success=False, error="Webhook URL is not configured")
        method = str(config.get("method") or "POST").upper()
        if method not in {"POST", "PUT", "PATCH"}:
            return DeliveryResult(success=False, error="Webhook method must be POST, PUT, or PATCH")
        try:
            pinned = await validate_and_pin(url, allowlist=settings.ssrf_allowlist)
        except SSRFError as exc:
            return DeliveryResult(success=False, error=f"blocked_ssrf: {exc}")

        body = render_webhook_body(payload, config.get("payload_template"))
        timestamp = str(int(time.time()))
        headers: dict[str, str] = {str(k): str(v) for k, v in (config.get("headers") or {}).items()}
        headers["Host"] = pinned.host_header
        headers.setdefault("Content-Type", "application/json")
        headers["User-Agent"] = "APIMon-Webhook/1.0"
        headers["X-APIMon-Timestamp"] = timestamp
        headers["X-APIMon-Event"] = str(payload.get("event") or "alert")
        headers["X-APIMon-Delivery"] = str(payload.get("delivery_id") or "")
        secret = str(config.get("hmac_secret") or "")
        if secret:
            headers["X-APIMon-Signature"] = sign_webhook(body, secret, timestamp)

        timeout_s = float(config.get("timeout_s") or 10.0)
        try:
            async with httpx.AsyncClient(timeout=timeout_s, follow_redirects=False) as client:
                response = await client.request(
                    method,
                    pinned.pinned_url,
                    content=body,
                    headers=headers,
                    extensions={"sni_hostname": pinned.sni_hostname},
                )
        except httpx.TimeoutException:
            return DeliveryResult(success=False, error=f"Webhook timed out after {timeout_s:g}s")
        except httpx.HTTPError as exc:
            return DeliveryResult(success=False, error=" ".join(str(exc).split())[:300] or "Webhook request failed")
        except Exception as exc:  # pragma: no cover - defensive
            return DeliveryResult(success=False, error=" ".join(str(exc).split())[:300] or "Webhook request failed")
        if 200 <= response.status_code < 300:
            return DeliveryResult(success=True, response_status=response.status_code)
        return DeliveryResult(
            success=False,
            response_status=response.status_code,
            error=f"Webhook returned HTTP {response.status_code}",
        )

    async def send_test(
        self,
        config: dict[str, Any],
        settings: Settings,
        secret_box: SecretBox | None = None,
    ) -> DeliveryResult:
        return await self.send(config, test_payload(settings), settings, secret_box)
