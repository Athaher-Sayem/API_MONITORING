import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from apimon.monitor.runner import CheckTarget, run_check

ALLOW_LOOPBACK = ["127.0.0.0/8"]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D401
        return

    def _send(self, status: int, body: bytes, headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/ok"):
            time.sleep(0.02)
            self._send(
                200,
                json.dumps({"status": "healthy", "items": [1, 2, 3]}).encode(),
                {"Set-Cookie": "session=supersecret", "X-Custom": "visible"},
            )
        elif self.path == "/slow":
            time.sleep(0.25)
            self._send(200, b'{"ok": true}')
        elif self.path == "/notfound":
            self._send(404, b'{"error": "missing"}')
        elif self.path == "/error":
            self._send(500, b"server exploded")
        elif self.path == "/plain":
            body = b"plain text body"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/ok")
            self.end_headers()
        elif self.path == "/redirect-private":
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()
        elif self.path == "/hang":
            time.sleep(1.0)
            self._send(200, b"{}")
        else:
            self._send(200, b"{}")

    do_HEAD = do_GET


@pytest.fixture(scope="module")
def server_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def target(url: str, **overrides) -> CheckTarget:
    defaults = dict(
        method="GET",
        url=url,
        headers={},
        query_params={},
        body=None,
        timeout_s=2.0,
        expected_status=[200],
        assertions=[],
        max_latency_ms=None,
        follow_redirects=False,
    )
    defaults.update(overrides)
    return CheckTarget(**defaults)


@pytest.mark.asyncio
async def test_successful_check_captures_status_timings_and_sanitizes_headers(server_url):
    outcome = await run_check(target(server_url + "/ok?x=1", query_params={"extra": "yes"}), allowlist=ALLOW_LOOPBACK)
    assert outcome.success is True
    assert outcome.status_code == 200
    assert outcome.error_type is None
    assert outcome.response_size > 0
    assert outcome.total_ms >= 15
    assert outcome.ttfb_ms is not None and outcome.ttfb_ms >= 0
    assert outcome.connect_ms is not None and outcome.connect_ms >= 0
    assert outcome.response_headers.get("set-cookie") in ("[REDACTED]", None)
    assert outcome.response_headers.get("x-custom") == "visible"
    assert outcome.body_snippet is None


@pytest.mark.asyncio
async def test_unexpected_status_is_failure_with_body_snippet(server_url):
    outcome = await run_check(target(server_url + "/notfound"), allowlist=ALLOW_LOOPBACK)
    assert outcome.success is False
    assert outcome.status_code == 404
    assert outcome.error_type == "unexpected_status"
    assert "missing" in (outcome.body_snippet or "")


@pytest.mark.asyncio
async def test_expected_status_override_accepts_404(server_url):
    outcome = await run_check(target(server_url + "/notfound", expected_status=[404]), allowlist=ALLOW_LOOPBACK)
    assert outcome.success is True
    assert outcome.status_code == 404


@pytest.mark.asyncio
async def test_contains_and_json_path_assertions(server_url):
    ok = await run_check(
        target(
            server_url + "/ok",
            assertions=[
                {"type": "contains", "value": "healthy"},
                {"type": "json_path_equals", "path": "status", "value": "healthy"},
                {"type": "json_path_equals", "path": "items.1", "value": 2},
            ],
        ),
        allowlist=ALLOW_LOOPBACK,
    )
    assert ok.success is True
    assert ok.assertion_failures == []

    bad = await run_check(
        target(
            server_url + "/ok",
            assertions=[
                {"type": "contains", "value": "does-not-exist"},
                {"type": "json_path_equals", "path": "status", "value": "down"},
            ],
        ),
        allowlist=ALLOW_LOOPBACK,
    )
    assert bad.success is False
    assert bad.error_type == "assertion_failed"
    assert len(bad.assertion_failures) == 2


@pytest.mark.asyncio
async def test_timeout_error_taxonomy(server_url):
    outcome = await run_check(target(server_url + "/hang", timeout_s=0.15), allowlist=ALLOW_LOOPBACK)
    assert outcome.success is False
    assert outcome.error_type == "timeout"
    assert outcome.status_code is None


@pytest.mark.asyncio
async def test_follow_redirects_and_block_redirect_to_private_address(server_url):
    not_followed = await run_check(target(server_url + "/redirect"), allowlist=ALLOW_LOOPBACK)
    assert not_followed.status_code == 302
    assert not_followed.success is False

    followed = await run_check(target(server_url + "/redirect", follow_redirects=True), allowlist=ALLOW_LOOPBACK)
    assert followed.success is True
    assert followed.status_code == 200

    blocked = await run_check(target(server_url + "/redirect-private", follow_redirects=True), allowlist=ALLOW_LOOPBACK)
    assert blocked.success is False
    assert blocked.error_type == "blocked_ssrf"


@pytest.mark.asyncio
async def test_blocked_ssrf_target_never_connects(server_url):
    outcome = await run_check(target("http://169.254.169.254/latest/meta-data/"), allowlist=ALLOW_LOOPBACK)
    assert outcome.success is False
    assert outcome.error_type == "blocked_ssrf"


@pytest.mark.asyncio
async def test_latency_threshold_and_head_requests(server_url):
    slow = await run_check(target(server_url + "/slow", max_latency_ms=50), allowlist=ALLOW_LOOPBACK)
    assert slow.success is True
    assert slow.latency_exceeded is True
    head = await run_check(target(server_url + "/ok", method="HEAD"), allowlist=ALLOW_LOOPBACK)
    assert head.status_code == 200
    assert head.success is True


@pytest.mark.asyncio
async def test_connection_refused_error(server_url):
    # Bind then close to find an unused port locally.
    import socket

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    outcome = await run_check(target(f"http://127.0.0.1:{port}/unreachable", timeout_s=0.5), allowlist=ALLOW_LOOPBACK)
    assert outcome.success is False
    # Closed local ports can surface as a connect timeout on Windows; classification is unit-tested separately.
    assert outcome.error_type in {"connection_refused", "connection_error", "timeout"}


def test_connect_error_classification():
    from apimon.monitor.runner import _classify_connect_error

    assert _classify_connect_error(Exception("Connection refused (10061)"))[0] == "connection_refused"
    assert _classify_connect_error(Exception("SSL: CERTIFICATE_VERIFY_FAILED"))[0] == "tls_error"
    assert _classify_connect_error(Exception("getaddrinfo failed"))[0] == "dns_failure"
