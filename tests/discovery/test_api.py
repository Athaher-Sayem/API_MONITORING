from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from apimon.core.config import Settings
from apimon.discovery.models import DiscoveryOptions
from apimon.discovery.scope import DiscoveryScope
from apimon.discovery.service import discover_site


class SiteState:
    reports = False
    legacy = True
    order_summary = "List orders"
    meta_token: str | None = None
    requested: list[str] = []
    post_requests = 0
    file_token: str | None = None


class SiteHandler(BaseHTTPRequestHandler):
    origin = ""

    def log_message(self, *args):  # noqa: N802
        return

    def _send(self, status: int, body: str | bytes, content_type: str = "application/json") -> None:
        payload = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _json(self, status: int, body: object) -> None:
        self._send(status, json.dumps(body), "application/json")

    def do_GET(self):  # noqa: N802
        path = urlsplit(self.path).path
        SiteState.requested.append(path)
        if path == "/robots.txt":
            self._send(200, "User-agent: *\nDisallow: /private\n", "text/plain")
            return
        if path == "/sitemap.xml":
            self._send(
                200,
                f"<urlset><url><loc>{self.origin}/about</loc></url></urlset>",
                "application/xml",
            )
            return
        if path == "/":
            meta = (
                f'<meta name="apimon-verification" content="{SiteState.meta_token}">'
                if SiteState.meta_token
                else ""
            )
            self._send(
                200,
                f"<!doctype html><html><head>{meta}<title>Fixture</title>"
                '<script src="/assets/app.js"></script></head>'
                '<body><h1>Fixture site</h1><a href="/about">About</a>'
                '<a href="/api/v1/status">Status</a>'
                '<a href="/api/v1/secret">Secret</a>'
                '<a href="/api/v1/ghost">Ghost</a>'
                '<form action="/api/v1/contact" method="POST">'
                '<input name="email"><input name="message"><button type="submit">Send</button></form>'
                "</body></html>",
                "text/html",
            )
            return
        if path == "/about":
            self._send(200, "<html><body><h1>About</h1><a href='/private/page'>Private</a></body></html>", "text/html")
            return
        if path == "/private/page":
            self._send(200, "<html><body>Secret private page</body></html>", "text/html")
            return
        if path == "/.well-known/apimon-verification.txt":
            if SiteState.file_token:
                self._send(200, SiteState.file_token, "text/plain")
            else:
                self._send(404, "not found", "text/plain")
            return
        if path == "/assets/app.js":
            legacy = "fetch('/api/v1/legacy');" if SiteState.legacy else ""
            reports = "fetch('/api/v1/reports');" if SiteState.reports else ""
            self._send(
                200,
                "const baseURL = '/api/v1';\n"
                "async function boot(userId) {\n"
                "  await fetch('/api/v1/products/123');\n"
                "  await axios.post('/api/v1/cart/items', { product_id: 1, quantity: 2 });\n"
                "  await fetch(`/api/v1/users/${userId}/profile`);\n"
                "  const health = '/api/v1/health';\n"
                "  await fetch('/api/v1/missing');\n"
                f"  {legacy}\n  {reports}\n"
                "}\n",
                "application/javascript",
            )
            return
        if path == "/openapi.json":
            self._json(
                200,
                {
                    "openapi": "3.0.3",
                    "info": {"title": "Fixture API", "version": "1.0.0"},
                    "paths": {
                        "/api/v1/orders": {
                            "get": {
                                "summary": SiteState.order_summary,
                                "responses": {"200": {"description": "ok"}},
                            },
                            "post": {
                                "summary": "Create order",
                                "responses": {"201": {"description": "created"}},
                            },
                        },
                        "/api/v1/orders/{order_id}": {
                            "get": {
                                "summary": "Get order",
                                "parameters": [
                                    {
                                        "name": "order_id",
                                        "in": "path",
                                        "required": True,
                                        "schema": {"type": "string"},
                                    }
                                ],
                                "responses": {"200": {"description": "ok"}},
                            }
                        },
                    },
                },
            )
            return
        if path.startswith("/api/v1/products/"):
            self._json(200, {"id": 1, "name": "Widget", "price": 9.99})
            return
        if path == "/api/v1/users/1/profile":
            self._json(200, {"id": 1, "name": "Ada", "roles": ["admin"]})
            return
        if path in {"/api/v1/health", "/api/v1/status"}:
            self._json(200, {"status": "ok"})
            return
        if path == "/api/v1/orders":
            self._json(200, {"items": [{"id": 1, "status": "open"}], "total": 1})
            return
        if path == "/api/v1/orders/1":
            self._json(404, {"detail": "Order not found"})
            return
        if path == "/api/v1/legacy":
            self._json(200, {"legacy": True})
            return
        if path == "/api/v1/reports":
            self._json(200, {"reports": []})
            return
        if path == "/api/v1/secret":
            self._json(401, {"detail": "Authentication required"})
            return
        if path == "/api/v1/missing" or path == "/api/v1/contact":
            self._json(404, {"detail": "Not found"})
            return
        # Single-page-app fallback for any unknown path, including /api/v1/ghost.
        self._send(200, "<!doctype html><html><body><div id='app'>SPA fallback</div></body></html>", "text/html")

    def do_POST(self):  # noqa: N802
        SiteState.post_requests += 1
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self._json(201, {"created": True})

    def do_HEAD(self):  # noqa: N802
        self.do_GET()


@pytest.fixture(scope="module")
def site():
    SiteState.requested = []
    SiteState.post_requests = 0
    SiteState.reports = False
    SiteState.legacy = True
    SiteState.order_summary = "List orders"
    SiteState.meta_token = None
    SiteState.file_token = None
    server = ThreadingHTTPServer(("127.0.0.1", 0), SiteHandler)
    SiteHandler.origin = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SiteHandler.origin
    server.shutdown()
    server.server_close()


def _allow_local(client: TestClient) -> None:
    client.app.state.settings.ssrf_allowlist = ["127.0.0.0/8"]


def _wait_for_run(client: TestClient, run_id: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    last: dict = {}
    while time.time() < deadline:
        response = client.get(f"/api/v1/discovery/runs/{run_id}")
        assert response.status_code == 200, response.text
        last = response.json()
        if last["status"] in {"completed", "failed", "cancelled"}:
            return last
        time.sleep(0.05)
    raise AssertionError(f"Discovery run did not finish in time: {last}")


def _start_discovery(client: TestClient, project_id: str, url: str, **options) -> dict:
    payload = {"url": url, "mode": "static", "max_pages": 5, "max_scripts": 10, "max_probes": 30, "max_requests": 120}
    payload.update(options)
    response = client.post(f"/api/v1/projects/{project_id}/discovery/url", json=payload)
    assert response.status_code == 202, response.text
    return response.json()


def _candidate_map(detail: dict) -> dict[tuple[str, str], dict]:
    return {(item["method"], item["path"]): item for item in detail["candidates"]}


def test_url_discovery_end_to_end_review_activate_and_rescan(owner_client: TestClient, site: str):
    client = owner_client
    _allow_local(client)
    project = client.post("/api/v1/projects", json={"name": "Fixture Site"}).json()
    assert project["base_url"] is None

    run = _start_discovery(client, project["id"], f"{site}/")
    assert run["status"] in {"queued", "running", "completed"}
    assert run["scope"]["verified"] is True
    detail = _wait_for_run(client, run["id"])
    assert detail["status"] == "completed", detail
    assert detail["error"] is None
    assert detail["discovered_count"] >= 9

    project_after = client.get(f"/api/v1/projects/{project['id']}").json()
    assert project_after["base_url"] == site

    candidates = _candidate_map(detail)
    orders = candidates[("GET", "/api/v1/orders")]
    assert orders["confidence"] == "high"
    assert {"openapi", "probe"} <= set(orders["sources"])
    assert orders["baseline"]["status_code"] == 200
    assert orders["baseline"]["expected_status"] == [200]
    assert orders["baseline"]["schema"]["fields"]["total"]["type"] == "number"
    assert orders["change_type"] == "added"
    assert orders["approval_status"] == "pending"

    order_by_id = candidates[("GET", "/api/v1/orders/{order_id}")]
    assert order_by_id["confidence"] == "high"
    assert any(param["name"] == "order_id" and param["in"] == "path" for param in order_by_id["parameters"])
    assert order_by_id["baseline"]["status_code"] == 404
    assert order_by_id["baseline"]["expected_status"] is None

    post_order = candidates[("POST", "/api/v1/orders")]
    assert post_order["safe_method"] is False
    assert post_order["baseline"] is None
    assert post_order["confidence"] == "high"

    products = candidates[("GET", "/api/v1/products/{id}")]
    assert products["confidence"] == "high"
    assert products["baseline"]["status_code"] == 200
    assert "js_call" in products["sources"]

    profile = candidates[("GET", "/api/v1/users/{userId}/profile")]
    assert profile["baseline"]["status_code"] == 200

    cart = candidates[("POST", "/api/v1/cart/items")]
    assert cart["safe_method"] is False

    health = candidates[("GET", "/api/v1/health")]
    assert health["confidence"] == "medium"

    secret = candidates[("GET", "/api/v1/secret")]
    assert secret["auth_required"] is True
    assert secret["baseline"]["status_code"] == 401
    assert secret["baseline"]["auth_required"] is True

    ghost = candidates[("GET", "/api/v1/ghost")]
    assert ghost["soft_404"] is True
    assert ghost["baseline"]["soft_404"] is True

    missing = candidates[("GET", "/api/v1/missing")]
    assert missing["baseline"]["status_code"] == 404
    assert missing["soft_404"] is False

    contact = candidates[("POST", "/api/v1/contact")]
    assert contact["safe_method"] is False

    legacy = candidates[("GET", "/api/v1/legacy")]
    assert legacy["baseline"]["status_code"] == 200

    # Third-party and static asset URLs are never catalogued; writes are never executed.
    all_paths = {item["path"] for item in detail["candidates"]}
    assert all("thirdparty.example" not in path for path in all_paths)
    assert all("logo.png" not in path for path in all_paths)
    assert "/private/page" not in SiteState.requested
    assert SiteState.post_requests == 0

    # Scope settings and verification metadata are exposed for the review UI.
    settings_payload = client.get(f"/api/v1/projects/{project['id']}/discovery/settings").json()
    assert settings_payload["verified"] is True
    assert settings_payload["primary_host"] == "127.0.0.1"
    assert "verification_instructions" in settings_payload
    updated = client.put(
        f"/api/v1/projects/{project['id']}/discovery/settings",
        json={"schedule_enabled": True, "interval_hours": 12, "allow_subdomains": False},
    ).json()
    assert updated["schedule"] == {"enabled": True, "interval_hours": 12}

    # Apply selected candidates: safe GET/HEAD activate, auth-required and write methods stay paused.
    selected_ids = [
        orders["id"],
        order_by_id["id"],
        products["id"],
        profile["id"],
        health["id"],
        legacy["id"],
        secret["id"],
        post_order["id"],
    ]
    applied = client.post(
        f"/api/v1/discovery/runs/{run['id']}/apply",
        json={"candidate_ids": selected_ids, "activate": True},
    )
    assert applied.status_code == 200, applied.text
    counts = applied.json()
    assert counts["added"] == 8
    assert counts["activated"] == 6  # orders, order id, products, profile, health, legacy
    assert counts["needs_auth"] == 1  # secret
    assert counts["paused"] == 1  # write POST /api/v1/orders
    assert SiteState.post_requests == 0

    endpoints = client.get(f"/api/v1/projects/{project['id']}/endpoints?page_size=100").json()["items"]
    by_key = {(item["method"], item["path"]): item for item in endpoints}
    assert len(endpoints) == 8
    active_orders = by_key[("GET", "/api/v1/orders")]
    assert active_orders["is_paused"] is False
    assert active_orders["expected_status"] == [200]
    assert active_orders["framework"] == "openapi"
    assert active_orders["group_name"] == "orders"
    assert active_orders["source_origin"] == "url_discovery"
    assert active_orders["next_run_at"] is not None
    assert active_orders["description"] == "List orders"
    assert by_key[("GET", "/api/v1/products/{id}")]["is_paused"] is False
    assert by_key[("GET", "/api/v1/products/{id}")]["framework"] == "javascript"
    assert by_key[("GET", "/api/v1/secret")]["is_paused"] is True
    assert by_key[("POST", "/api/v1/orders")]["is_paused"] is True
    assert by_key[("POST", "/api/v1/orders")]["safety_acknowledged"] is False

    # Applying the same explicit selection again must not duplicate endpoints.
    repeat = client.post(
        f"/api/v1/discovery/runs/{run['id']}/apply",
        json={"candidate_ids": [orders["id"], post_order["id"]]},
    ).json()
    assert repeat["added"] == 0
    assert len(client.get(f"/api/v1/projects/{project['id']}/endpoints?page_size=100").json()["items"]) == 8
    legacy_endpoint_id = by_key[("GET", "/api/v1/legacy")]["id"]
    orders_endpoint_id = active_orders["id"]

    # Second discovery: new endpoint, changed metadata and a removed endpoint produce a review diff.
    SiteState.reports = True
    SiteState.legacy = False
    SiteState.order_summary = "List all orders"
    run2 = _start_discovery(client, project["id"], f"{site}/", max_pages=5)
    detail2 = _wait_for_run(client, run2["id"])
    assert detail2["status"] == "completed", detail2
    candidates2 = _candidate_map(detail2)
    reports = candidates2[("GET", "/api/v1/reports")]
    assert reports["change_type"] == "added"
    assert reports["existing_endpoint_id"] is None
    legacy_removed = candidates2[("GET", "/api/v1/legacy")]
    assert legacy_removed["change_type"] == "removed"
    assert legacy_removed["existing_endpoint_id"] == legacy_endpoint_id
    changed_orders = candidates2[("GET", "/api/v1/orders")]
    assert changed_orders["change_type"] == "changed"
    assert changed_orders["existing_endpoint_id"] == orders_endpoint_id
    assert candidates2[("GET", "/api/v1/products/{id}")]["change_type"] == "unchanged"
    assert candidates2[("GET", "/api/v1/products/{id}")]["approval_status"] == "monitored"
    assert changed_orders["existing_endpoint_id"] == orders_endpoint_id

    # Reject the soft-404 ghost candidate.
    ghost2 = candidates2[("GET", "/api/v1/ghost")]
    rejected = client.post(
        f"/api/v1/discovery/runs/{run2['id']}/reject",
        json={"candidate_ids": [ghost2["id"]]},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["rejected"] == 1

    # Apply the new endpoint, the changed metadata and the removal.
    applied2 = client.post(
        f"/api/v1/discovery/runs/{run2['id']}/apply",
        json={"candidate_ids": [reports["id"], changed_orders["id"], legacy_removed["id"]], "activate": True},
    )
    assert applied2.status_code == 200, applied2.text
    counts2 = applied2.json()
    assert counts2["added"] == 1
    assert counts2["updated"] == 1
    assert counts2["removed"] == 1
    assert counts2["activated"] == 2  # new reports + changed orders remains active
    changed_endpoint = client.get(f"/api/v1/endpoints/{orders_endpoint_id}").json()
    assert changed_endpoint["description"] == "List all orders"
    assert client.get(f"/api/v1/endpoints/{legacy_endpoint_id}").status_code == 404

    # Run history lists both runs newest first.
    history = client.get(f"/api/v1/projects/{project['id']}/discovery/runs").json()
    assert history["total"] == 2
    assert history["items"][0]["id"] == run2["id"]

    # Cancelling a completed run is rejected clearly.
    cancel = client.post(f"/api/v1/discovery/runs/{run['id']}/cancel")
    assert cancel.status_code == 409


def test_domain_verification_gates_probes_and_activation(tmp_path, site: str):
    from apimon.main import create_app

    settings = Settings(
        data_dir=tmp_path / "verify-data",
        enable_background=False,
        test_mode=False,
        ssrf_allowlist=["127.0.0.0/8"],
        base_url="http://127.0.0.1:8094",
    )
    app = create_app(settings)
    SiteState.meta_token = None
    SiteState.file_token = None
    with TestClient(app) as client:
        setup = client.post(
            "/api/v1/auth/setup",
            json={"name": "Owner", "email": "owner@example.com", "password": "correct horse battery"},
        )
        assert setup.status_code == 201, setup.text
        client.headers.update({"X-CSRF-Token": setup.json()["csrf_token"]})

        project = client.post(
            "/api/v1/projects",
            json={"name": "Unverified Site", "base_url": site},
        )
        assert project.status_code == 201, project.text
        project_id = project.json()["id"]

        run = _start_discovery(client, project_id, f"{site}/")
        detail = _wait_for_run(client, run["id"])
        assert detail["status"] == "completed", detail
        assert detail["scope"]["verified"] is False
        assert detail["stats"]["baseline"]["probed"] == 0
        assert any("verify domain ownership" in warning.lower() for warning in detail["warnings"])
        assert all((item["baseline"] or {}).get("source") != "probe" for item in detail["candidates"])
        safe_candidate = next(
            item for item in detail["candidates"] if item["method"] == "GET" and item["path"] == "/api/v1/products/{id}"
        )

        blocked = client.post(
            f"/api/v1/discovery/runs/{run['id']}/apply",
            json={"candidate_ids": [safe_candidate["id"]], "activate": True},
        )
        assert blocked.status_code == 403, blocked.text
        assert blocked.json()["error"]["code"] == "domain_not_verified"

        paused_only = client.post(
            f"/api/v1/discovery/runs/{run['id']}/apply",
            json={"candidate_ids": [safe_candidate["id"]], "activate": False},
        )
        assert paused_only.status_code == 200, paused_only.text
        assert paused_only.json()["paused"] == 1
        assert paused_only.json()["activated"] == 0

        not_yet = client.post(f"/api/v1/projects/{project_id}/discovery/verify-domain")
        assert not_yet.status_code == 200, not_yet.text
        assert not_yet.json()["verified"] is False
        token = not_yet.json()["verification_instructions"]["file"]["content"]
        assert token

        SiteState.meta_token = token
        try:
            verified = client.post(f"/api/v1/projects/{project_id}/discovery/verify-domain")
        finally:
            SiteState.meta_token = None
        assert verified.status_code == 200, verified.text
        verified_payload = verified.json()
        assert verified_payload["verified"] is True
        assert verified_payload["verified_now"] is True
        assert verified_payload["method"] == "html_meta"

        run2 = _start_discovery(client, project_id, f"{site}/")
        detail2 = _wait_for_run(client, run2["id"])
        assert detail2["status"] == "completed", detail2
        assert detail2["scope"]["verified"] is True
        assert detail2["stats"]["baseline"]["probed"] >= 4
        probes = [item for item in detail2["candidates"] if (item["baseline"] or {}).get("source") == "probe"]
        assert probes
        candidate2 = next(
            item for item in detail2["candidates"] if item["method"] == "GET" and item["path"] == "/api/v1/products/{id}"
        )
        assert candidate2["baseline"]["status_code"] == 200
        applied = client.post(
            f"/api/v1/discovery/runs/{run2['id']}/apply",
            json={"candidate_ids": [candidate2["id"]], "activate": True},
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["activated"] == 1
        endpoints = client.get(f"/api/v1/projects/{project_id}/endpoints").json()["items"]
        target = next(item for item in endpoints if item["path"] == "/api/v1/products/{id}")
        assert target["is_paused"] is False
        assert target["expected_status"] == [200]


@pytest.mark.asyncio
async def test_unverified_scope_skips_probing_and_browser_fallback(tmp_path, site: str, monkeypatch):
    settings = Settings(
        data_dir=tmp_path / "data",
        enable_background=False,
        test_mode=True,
        ssrf_allowlist=["127.0.0.0/8"],
    )
    unverified = DiscoveryScope(
        hosts=["127.0.0.1"],
        verified=False,
        verification_token="apimon-verify-test-token",
    )
    outcome = await discover_site(
        f"{site}/",
        site,
        unverified,
        settings,
        DiscoveryOptions(mode="auto", probe=True, max_probes=5, max_requests=80),
    )
    assert outcome.stats["baseline"]["probed"] == 0
    assert any("not verified" in warning for warning in outcome.warnings)
    assert all(not (item.baseline or {}).get("source") == "probe" for item in outcome.candidates)
    assert outcome.mode_used == "static+js"

    monkeypatch.setattr("apimon.discovery.service.browser_available", lambda: False)
    verified = DiscoveryScope(
        hosts=["127.0.0.1"],
        verified=True,
        verification_token="apimon-verify-test-token",
    )
    outcome2 = await discover_site(
        f"{site}/",
        site,
        verified,
        settings,
        DiscoveryOptions(mode="static", probe=True, max_probes=6, max_requests=80),
    )
    assert outcome2.stats["baseline"]["probed"] >= 4
    assert any(item.baseline and item.baseline.get("source") == "probe" for item in outcome2.candidates)

    fallback = await discover_site(
        f"{site}/",
        site,
        verified,
        settings,
        DiscoveryOptions(mode="auto", probe=False, max_requests=80),
    )
    assert fallback.mode_used == "static+js"
    assert any("Playwright is not installed" in warning for warning in fallback.warnings)
