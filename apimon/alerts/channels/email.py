from __future__ import annotations

import asyncio
import smtplib
from email.message import EmailMessage
from typing import Any

from apimon.alerts.channels.base import AlertChannel, DeliveryResult
from apimon.alerts.templates import render_alert_email
from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox
from apimon.core.time import isoformat, utcnow


def _safe_error(exc: Exception, secret: str | None = None) -> str:
    message = f"{type(exc).__name__}: {exc}"
    if secret:
        message = message.replace(secret, "[REDACTED]")
    return " ".join(message.split())[:300]


def _send_sync(config: dict[str, Any], subject: str, text_body: str, html_body: str) -> None:
    host = str(config["host"])
    port = int(config.get("port") or 587)
    username = str(config.get("username") or "")
    password = str(config.get("password") or "")
    tls_mode = str(config.get("tls_mode") or "starttls")
    from_address = str(config["from_address"])
    recipients = [str(r) for r in (config.get("to_addresses") or []) if str(r).strip()]
    if not recipients:
        raise ValueError("Email channel has no recipients")
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = from_address
    message["To"] = ", ".join(recipients)
    message.set_content(text_body)
    message.add_alternative(html_body, subtype="html")

    timeout = float(config.get("timeout_s") or 10.0)
    if tls_mode == "ssl":
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=timeout)
    else:
        server = smtplib.SMTP(host, port, timeout=timeout)
    try:
        server.ehlo()
        if tls_mode == "starttls":
            server.starttls()
            server.ehlo()
        if username:
            server.login(username, password)
        server.send_message(message)
    finally:
        try:
            server.quit()
        except Exception:
            try:
                server.close()
            except Exception:
                pass


async def send_email_message(config: dict[str, Any], subject: str, text_body: str, html_body: str) -> DeliveryResult:
    """Send a pre-rendered email (used for scheduled report digests)."""
    try:
        await asyncio.to_thread(_send_sync, config, subject, text_body, html_body)
        return DeliveryResult(success=True, response_status=250)
    except Exception as exc:
        return DeliveryResult(success=False, error=_safe_error(exc, str(config.get("password") or "")))


class EmailChannel(AlertChannel):
    channel_type = "email"

    async def send(
        self,
        config: dict[str, Any],
        payload: dict[str, Any],
        settings: Settings,
        secret_box: SecretBox | None = None,
        *,
        product_name: str = "APIMon",
    ) -> DeliveryResult:
        subject, text_body, html_body = render_alert_email(payload, product_name=product_name)
        return await send_email_message(config, subject, text_body, html_body)

    async def send_test(
        self,
        config: dict[str, Any],
        settings: Settings,
        secret_box: SecretBox | None = None,
    ) -> DeliveryResult:
        payload = test_payload(settings)
        return await self.send(config, payload, settings, secret_box)


def test_payload(settings: Settings, *, product_name: str = "APIMon") -> dict[str, Any]:
    return {
        "event": "test",
        "severity": "info",
        "summary": "This is a test notification from APIMon. Your alert channel is configured correctly.",
        "project": {"id": "", "name": product_name},
        "endpoint": {"id": "", "name": "Test endpoint", "method": "GET", "path": "/health"},
        "status_code": 200,
        "latency_ms": 42,
        "occurred_at": isoformat(utcnow()),
        "dashboard_url": f"{settings.base_url.rstrip('/')}/settings",
    }
