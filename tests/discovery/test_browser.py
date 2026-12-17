from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from apimon.core.config import Settings
from apimon.discovery.browser_crawler import browser_available, discover_with_browser
from apimon.discovery.models import DiscoveryOptions
from apimon.discovery.scope import DiscoveryScope
from apimon.discovery.service import discover_site

pytestmark = pytest.mark.skipif(not browser_available(), reason="playwright not installed")


class SpaHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: N802
        return

    def _send(self, status: int, body: str, content_type: str) -> None:
        payload = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in {"/", "/products/1"}:
            self._send(
                200,
                "<!doctype html><html><body><div id='root'>Loading…</div>"
                "<script src='/app.js'></script></body></html>",
                "text/html",
            )
            return
        if path == "/app.js":
            self._send(
                200,
                "fetch('/api/v1/recommendations').then(r => r.json()).then(d => {\n"
                "  document.getElementById('root').innerHTML = '<a href=\"/products/1\">Product ' + d.items[0].id + '</a>';\n"
                "});\n"
                "if (location.pathname.startsWith('/products/')) { fetch('/api/v1/products/1'); }\n"
                "fetch('https://thirdparty.example/collect').catch(() => {});\n",
                "application/javascript",
            )
            return
        if path == "/api/v1/recommendations":
            self._send(200, json.dumps({"items": [{"id": 7, "name": "Widget"}]}), "application/json")
            return
        if path == "/api/v1/products/1":
            self._send(200, json.dumps({"id": 1, "name": "Widget", "price": 9.99}), "application/json")
            return
        self._send(404, "not found", "text/plain")


@pytest.fixture(scope="module")
def spa():
    server = ThreadingHTTPServer(("127.0.0.1", 0), SpaHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.mark.asyncio
async def test_browser_capture_discovers_rendered_api_calls(tmp_path, spa: str):
    settings = Settings(
        data_dir=tmp_path / "data",
        enable_background=False,
        test_mode=True,
        ssrf_allowlist=["127.0.0.0/8"],
    )
    scope = DiscoveryScope(hosts=["127.0.0.1"], verified=True, verification_token="token")
    result = await discover_with_browser(f"{spa}/", scope, settings, max_pages=3)
    assert result.used is True
    assert len(result.pages_visited) >= 1
    observed = {(item.method, item.path): item for item in result.observed}
    assert ("GET", "/api/v1/recommendations") in observed
    assert observed[("GET", "/api/v1/recommendations")].status_code == 200
    assert observed[("GET", "/api/v1/recommendations")].source_type == "browser"
    # Client-rendered anchor was followed to /products/1 where app.js fetches the product API.
    assert ("GET", "/api/v1/products/1") in observed
    assert any("/products/1" in url for url in result.pages_visited)
    assert all("thirdparty.example" not in item.source_url for item in result.observed)
    assert any("Blocked" in warning for warning in result.warnings)


@pytest.mark.asyncio
async def test_browser_scan_respects_ssrf_policy(tmp_path, spa: str):
    settings = Settings(data_dir=tmp_path / "data", enable_background=False, test_mode=True)
    scope = DiscoveryScope(hosts=["127.0.0.1"], verified=True, verification_token="token")
    result = await discover_with_browser(f"{spa}/", scope, settings)
    assert result.used is False
    assert result.observed == []
    assert any("blocked by the SSRF policy" in warning for warning in result.warnings)


@pytest.mark.asyncio
async def test_auto_mode_uses_browser_and_merges_evidence(tmp_path, spa: str):
    settings = Settings(
        data_dir=tmp_path / "data",
        enable_background=False,
        test_mode=True,
        ssrf_allowlist=["127.0.0.0/8"],
    )
    scope = DiscoveryScope(hosts=["127.0.0.1"], verified=True, verification_token="token")
    outcome = await discover_site(
        f"{spa}/",
        spa,
        scope,
        settings,
        DiscoveryOptions(mode="auto", probe=True, max_probes=5, max_requests=80),
    )
    assert outcome.mode_used == "browser+static+js"
    assert outcome.stats["browser_used"] is True
    by_key = {(item.method, item.path): item for item in outcome.candidates}
    recs = by_key[("GET", "/api/v1/recommendations")]
    assert recs.confidence == "high"
    assert "browser" in {entry["source_type"] for entry in recs.evidence}
    assert recs.baseline is not None
    assert recs.baseline.get("status_code") == 200
