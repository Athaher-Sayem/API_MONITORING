import hashlib
import hmac
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from aiosmtpd.controller import Controller

from apimon.alerts.channels.email import EmailChannel
from apimon.alerts.channels.registry import get_channel, registered_channels
from apimon.alerts.channels.webhook import WebhookChannel, render_webhook_body, sign_webhook
from apimon.alerts.rules import encrypt_channel_config, mask_channel_config
from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox, load_or_create_secret_key


class WebhookHandler(BaseHTTPRequestHandler):
    received: list = []
    flaky_count = 0

    def log_message(self, *args):
        return

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        type(self).received.append(
            {"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body}
        )
        if self.path == "/flaky":
            type(self).flaky_count += 1
            status = 500 if type(self).flaky_count == 1 else 200
        elif self.path == "/fail":
            status = 503
        else:
            status = 200
        self.send_response(status)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


@pytest.fixture(scope="module")
def webhook_server():
    WebhookHandler.received = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), WebhookHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def make_settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        secret_key=None,
        base_url="http://localhost:8000",
        ssrf_allowlist=["127.0.0.0/8"],
        enable_background=False,
    )


def sample_payload() -> dict:
    return {
        "event": "down",
        "severity": "critical",
        "summary": "GET /api/orders failed with HTTP 500",
        "project": {"id": "p1", "name": "Orders"},
        "endpoint": {"id": "e1", "name": "List orders", "method": "GET", "path": "/api/orders"},
        "status_code": 500,
        "latency_ms": 321,
        "error_type": "unexpected_status",
        "occurred_at": "2026-12-16T12:00:00Z",
        "dashboard_url": "http://localhost:8000/incidents/i1",
    }


def test_channel_registry_exposes_builtin_plugins():
    assert registered_channels() == ["email", "webhook"]
    assert get_channel("email").channel_type == "email"
    assert isinstance(get_channel("webhook"), WebhookChannel)
    with pytest.raises(ValueError):
        get_channel("slack")


@pytest.mark.asyncio
async def test_webhook_sends_signed_payload_with_custom_headers(tmp_path: Path, webhook_server: str):
    settings = make_settings(tmp_path)
    channel = WebhookChannel()
    config = {
        "url": webhook_server + "/hook",
        "method": "POST",
        "headers": {"X-Custom": "yes"},
        "hmac_secret": "s3cret-key",
        "timeout_s": 2,
    }
    result = await channel.send(config, sample_payload(), settings)
    assert result.success is True
    assert result.response_status == 200
    received = WebhookHandler.received[-1]
    assert received["path"] == "/hook"
    headers = received["headers"]
    assert headers["x-custom"] == "yes"
    assert headers["x-apimon-event"] == "down"
    timestamp = headers["x-apimon-timestamp"]
    expected = sign_webhook(received["body"], "s3cret-key", timestamp)
    assert headers["x-apimon-signature"] == expected
    # Verify independently with the documented message format.
    independent = "sha256=" + hmac.new(b"s3cret-key", f"{timestamp}.".encode() + received["body"], hashlib.sha256).hexdigest()
    assert headers["x-apimon-signature"] == independent
    body = json.loads(received["body"])
    assert body["event"] == "down"
    assert body["endpoint"]["path"] == "/api/orders"


@pytest.mark.asyncio
async def test_webhook_custom_payload_template(tmp_path: Path, webhook_server: str):
    settings = make_settings(tmp_path)
    channel = WebhookChannel()
    config = {
        "url": webhook_server + "/template",
        "method": "POST",
        "payload_template": '{"text":"{{event}} on {{endpoint.path}}","code":{{status_code}},"project":"{{project.name}}"}',
    }
    result = await channel.send(config, sample_payload(), settings)
    assert result.success is True
    body = json.loads(WebhookHandler.received[-1]["body"])
    assert body == {"text": "down on /api/orders", "code": 500, "project": "Orders"}


def test_render_webhook_body_escapes_quotes_for_json_templates():
    payload = {"event": "down", "endpoint": {"path": '/x"y'}, "status_code": 500}
    body = json.loads(render_webhook_body(payload, '{"path":"{{endpoint.path}}","status":{{status_code}}}'))
    assert body == {"path": '/x"y', "status": 500}


@pytest.mark.asyncio
async def test_webhook_blocks_private_target_and_reports_http_failures(tmp_path: Path, webhook_server: str):
    settings = make_settings(tmp_path)
    channel = WebhookChannel()
    blocked = await channel.send({"url": "http://169.254.169.254/latest/meta-data/"}, sample_payload(), settings)
    assert blocked.success is False
    assert "blocked_ssrf" in (blocked.error or "")
    failed = await channel.send({"url": webhook_server + "/fail", "timeout_s": 2}, sample_payload(), settings)
    assert failed.success is False
    assert failed.response_status == 503
    assert "503" in (failed.error or "")
    # Without the allowlist even loopback is blocked.
    strict = Settings(data_dir=tmp_path, secret_key=None, enable_background=False)
    loopback = await channel.send({"url": webhook_server + "/hook"}, sample_payload(), strict)
    assert loopback.success is False
    assert "blocked_ssrf" in (loopback.error or "")


def test_channel_config_encryption_and_masking_hide_secrets(tmp_path: Path):
    settings = make_settings(tmp_path)
    box = SecretBox.from_key(load_or_create_secret_key(settings))
    encrypted = asyncio_run(encrypt_channel_config(box, "webhook", {"url": "https://hooks.example.com/x", "hmac_secret": "top-secret", "headers": {"Authorization": "Bearer hidden"}}))
    assert "top-secret" not in encrypted and "hidden" not in encrypted
    import json

    decrypted = json.loads(box.decrypt(encrypted) or "{}")
    masked = mask_channel_config("webhook", decrypted)
    serialized = json.dumps(masked)
    assert "top-secret" not in serialized and "hidden" not in serialized
    assert masked["hmac_configured"] is True
    assert masked["header_names"] == ["Authorization"]

    email_encrypted = asyncio_run(
        encrypt_channel_config(
            box,
            "email",
            {
                "host": "smtp.example.com",
                "port": 587,
                "username": "apimon",
                "password": "smtp-secret",
                "tls_mode": "starttls",
                "from_address": "alerts@example.com",
                "to_addresses": ["ops@example.com"],
            },
        )
    )
    email_decrypted = json.loads(box.decrypt(email_encrypted) or "{}")
    email_masked = json.dumps(mask_channel_config("email", email_decrypted))
    assert "smtp-secret" not in email_masked
    assert '"password_configured": true' in email_masked


def asyncio_run(coro):
    import asyncio

    return asyncio.run(coro)


class SMTPHandler:
    def __init__(self) -> None:
        self.messages: list = []

    async def handle_DATA(self, server, session, envelope):  # noqa: N802
        self.messages.append(envelope)
        return "250 Message accepted for delivery"


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.mark.asyncio
async def test_email_channel_sends_html_and_plain_text_to_smtp(tmp_path: Path):
    settings = make_settings(tmp_path)
    handler = SMTPHandler()
    port = _free_port()
    controller = Controller(handler, hostname="127.0.0.1", port=port)
    controller.start()
    try:
        channel = EmailChannel()
        config = {
            "host": "127.0.0.1",
            "port": port,
            "username": "",
            "password": "",
            "tls_mode": "none",
            "from_address": "alerts@apimon.local",
            "to_addresses": ["ops@example.com", "oncall@example.com"],
            "timeout_s": 5,
        }
        result = await channel.send(config, sample_payload(), settings)
        assert result.success is True, result.error
        deadline = time.time() + 3
        while not handler.messages and time.time() < deadline:
            await asyncio_sleep(0.05)
        assert len(handler.messages) == 1
        envelope = handler.messages[0]
        assert set(envelope.rcpt_tos) == {"ops@example.com", "oncall@example.com"}
        raw = envelope.content.decode("utf-8", errors="ignore")
        assert "Subject: [APIMon] Endpoint is down: GET /api/orders" in raw
        assert "text/plain" in raw and "text/html" in raw
        assert "/api/orders" in raw
        assert "View in dashboard" in raw
        assert "http://localhost:8000/incidents/i1" in raw
    finally:
        controller.stop()


async def asyncio_sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)
