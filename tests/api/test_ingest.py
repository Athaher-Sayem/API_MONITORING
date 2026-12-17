import gzip
import json
import time

from fastapi.testclient import TestClient

from apimon.core.security.rate_limit import SlidingWindowLimiter


def _project(client: TestClient):
    response = client.post(
        "/api/v1/projects",
        json={"name": "Checkout API", "repo_url": "https://github.com/acme/checkout-api", "base_url": "http://127.0.0.1:9"},
    )
    assert response.status_code == 201, response.text
    project = response.json()
    endpoint = client.post(f"/api/v1/projects/{project['id']}/endpoints", json={"method": "GET", "path": "/api/v1/orders"})
    assert endpoint.status_code == 201
    return project, endpoint.json()


def _sdk_key(client: TestClient, project_id: str, name: str = "Checkout service"):
    response = client.post(f"/api/v1/projects/{project_id}/api-keys", json={"name": name, "kind": "sdk"})
    assert response.status_code == 201, response.text
    return response.json()


def _batch(batch_id: str, records: list, *, app_name: str = "checkout-api") -> dict:
    return {
        "batch_id": batch_id,
        "client": {"app_name": app_name, "language": "python", "framework": "fastapi", "sdk_version": "1.0.0", "sampling_rate": 0.5},
        "records": records,
    }


def _post_batch(client: TestClient, raw_key: str, payload: dict, *, compress: bool = True):
    body = json.dumps(payload).encode()
    headers = {"X-API-Key": raw_key, "Content-Type": "application/json"}
    if compress:
        body = gzip.compress(body)
        headers["Content-Encoding"] = "gzip"
    return client.post("/ingest/v1/batch", content=body, headers=headers)


def test_plain_php_sdk_is_available_for_download(client: TestClient):
    response = client.get("/api/v1/sdks/php/apimon.php")
    assert response.status_code == 200, response.text
    assert "text/plain" in response.headers["content-type"]
    assert "attachment" in response.headers["content-disposition"]
    assert "function apimon_install(array $config)" in response.text
    assert "X-API-Key" in response.text
    assert "apimon_sdk_normalize_route" in response.text


def test_api_keys_never_return_raw_key_twice(owner_client: TestClient):
    project, _ = _project(owner_client)
    created = _sdk_key(owner_client, project["id"])
    raw_key = created["raw_key"]
    assert raw_key.startswith("apm_sdk_")
    assert created["prefix"] in raw_key
    assert created["kind"] == "sdk"
    assert created["scopes"] == ["ingest:write"]
    assert created["is_active"] is True
    listing = owner_client.get(f"/api/v1/projects/{project['id']}/api-keys")
    assert listing.status_code == 200
    assert raw_key not in listing.text
    assert "key_hash" not in listing.text
    assert listing.json()["items"][0]["prefix"] == created["prefix"]
    public = owner_client.post(f"/api/v1/projects/{project['id']}/api-keys", json={"name": "Docs reader", "kind": "public_api"})
    assert public.status_code == 201
    assert public.json()["scopes"] == ["api:read"]
    bad_scope = owner_client.post(f"/api/v1/projects/{project['id']}/api-keys", json={"name": "Bad", "kind": "sdk", "scopes": ["api:read"]})
    assert bad_scope.status_code == 422


def test_ingest_batch_creates_realtime_endpoints_rollups_and_sdk_status(owner_client: TestClient):
    project, active_endpoint = _project(owner_client)
    key = _sdk_key(owner_client, project["id"])
    payload = _batch(
        "batch-00000001",
        [
            {"method": "GET", "route": "/api/v1/orders", "status_code": 200, "duration_ms": 85.2, "response_size": 1200, "trace_id": "t1"},
            {"method": "GET", "route": "/api/v1/carts/12345", "status_code": 500, "duration_ms": 340.5, "error_class": "RuntimeError", "error_message": "db unavailable", "trace_id": "t2"},
            {"method": "GET", "route": "/api/v1/orders", "status_code": 404, "duration_ms": 30.0, "trace_id": "t3"},
        ],
    )
    response = _post_batch(owner_client, key["raw_key"], payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["accepted"] == 3
    assert result["duplicate"] is False
    assert result["sdk_client_id"]

    duplicate = _post_batch(owner_client, key["raw_key"], payload)
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["accepted"] == 0

    endpoints = owner_client.get(f"/api/v1/projects/{project['id']}/endpoints?page_size=100").json()
    assert endpoints["total"] == 2
    by_path = {item["path"]: item for item in endpoints["items"]}
    realtime_endpoint = by_path["/api/v1/carts/{id}"]
    assert realtime_endpoint["source_origin"] == "real_traffic"
    assert realtime_endpoint["is_paused"] is True
    assert realtime_endpoint["framework"] == "python"
    assert by_path["/api/v1/orders"]["source_origin"] == "manual"

    history = owner_client.get(f"/api/v1/endpoints/{active_endpoint['id']}/results?range=1h&source=real_traffic").json()
    assert history["total"] == 2
    assert {item["status_code"] for item in history["items"]} == {200, 404}
    cart_history = owner_client.get(f"/api/v1/endpoints/{realtime_endpoint['id']}/results?range=1h").json()
    assert cart_history["total"] == 1
    assert cart_history["items"][0]["error_type"] == "http_5xx"
    assert cart_history["items"][0]["request_path"] == "/api/v1/carts/{id}"

    metrics = owner_client.get(f"/api/v1/projects/{project['id']}/metrics/timeseries?range=1h&source=real_traffic").json()
    assert sum(point["count"] for point in metrics["series"]) == 3
    assert metrics["summary"]["count"] == 3
    assert metrics["summary"]["error_count"] == 2
    assert metrics["summary"]["status_5xx"] == 1
    assert metrics["summary"]["status_4xx"] == 1

    overview = owner_client.get(f"/api/v1/projects/{project['id']}/real-traffic/overview?range=1h")
    assert overview.status_code == 200, overview.text
    data = overview.json()
    assert data["summary"]["count"] == 3
    assert data["summary"]["rpm"] > 0
    assert len(data["routes"]) == 2
    assert data["ingest_url"].endswith("/ingest/v1/batch")
    assert [route["path"] for route in data["coverage"]["routes_without_checks"]] == ["/api/v1/carts/{id}"]
    assert data["coverage"]["routes_without_checks"][0]["endpoint_id"] is None
    assert data["sdk_clients"][0]["name"] == "checkout-api"
    assert data["sdk_clients"][0]["connected"] is True
    assert data["sdk_clients"][0]["sampling_rate"] == 0.5
    # Active endpoint has real traffic, so it is not listed as a check without traffic.
    assert data["coverage"]["checks_without_traffic"] == []

    clients = owner_client.get(f"/api/v1/projects/{project['id']}/sdk-clients").json()["items"]
    assert len(clients) == 1 and clients[0]["connected"] is True

    # Heartbeat: empty batch updates last heartbeat without adding results.
    heartbeat = _post_batch(owner_client, key["raw_key"], _batch("heartbeat-0001", []))
    assert heartbeat.status_code == 200
    assert heartbeat.json()["accepted"] == 0
    after = owner_client.get(f"/api/v1/projects/{project['id']}/sdk-clients").json()["items"][0]
    assert after["last_heartbeat_at"] is not None


def test_ingest_auth_validation_revocation_and_payload_limits(owner_client: TestClient):
    project, _ = _project(owner_client)
    key = _sdk_key(owner_client, project["id"])
    payload = _batch("batch-auth-0001", [{"method": "GET", "route": "/api/v1/orders", "status_code": 200, "duration_ms": 10}])

    no_key = _post_batch(owner_client, "not-a-real-key", payload)
    assert no_key.status_code == 401
    assert no_key.json()["error"]["code"] == "invalid_api_key"

    public = owner_client.post(f"/api/v1/projects/{project['id']}/api-keys", json={"name": "Read key", "kind": "public_api"}).json()
    wrong_kind = _post_batch(owner_client, public["raw_key"], payload)
    assert wrong_kind.status_code == 401

    bad_gzip = owner_client.post("/ingest/v1/batch", content=b"not gzip", headers={"X-API-Key": key["raw_key"], "Content-Encoding": "gzip"})
    assert bad_gzip.status_code == 400
    assert bad_gzip.json()["error"]["code"] == "invalid_encoding"

    bad_payload = _post_batch(owner_client, key["raw_key"], {"batch_id": "x", "records": "nope"})
    assert bad_payload.status_code == 422
    raw_route = _post_batch(owner_client, key["raw_key"], _batch("batch-auth-0002", [{"method": "GET", "route": "/api/v1/orders?id=1", "status_code": 200, "duration_ms": 10}]))
    assert raw_route.status_code == 422

    # Decompressed payload limit is enforced.
    original_limit = owner_client.app.state.settings.max_ingest_body_bytes
    owner_client.app.state.settings.max_ingest_body_bytes = 200
    try:
        too_large = _post_batch(owner_client, key["raw_key"], _batch("batch-large-001", [{"method": "GET", "route": "/api/v1/orders", "status_code": 200, "duration_ms": 10, "trace_id": "x" * 60}]))
        assert too_large.status_code == 413
        assert too_large.json()["error"]["code"] == "payload_too_large"
    finally:
        owner_client.app.state.settings.max_ingest_body_bytes = original_limit

    # Revoke the key; further batches are rejected.
    assert owner_client.delete(f"/api/v1/api-keys/{key['id']}").status_code == 204
    revoked = _post_batch(owner_client, key["raw_key"], _batch("batch-revoked-1", [{"method": "GET", "route": "/api/v1/orders", "status_code": 200, "duration_ms": 10}]))
    assert revoked.status_code == 401

    # Rate limiting returns 429.
    key2 = _sdk_key(owner_client, project["id"], "Rate limited key")
    owner_client.app.state.ingest_limiter = SlidingWindowLimiter(max_events=1, window_seconds=60)
    first = _post_batch(owner_client, key2["raw_key"], _batch("batch-rate-0001", []))
    assert first.status_code == 200
    second = _post_batch(owner_client, key2["raw_key"], _batch("batch-rate-0002", []))
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "rate_limited"


def test_large_batch_of_1000_records_is_batched_quickly(owner_client: TestClient):
    project, _ = _project(owner_client)
    key = _sdk_key(owner_client, project["id"], "Load test")
    records = [
        {"method": "GET", "route": "/api/v1/orders", "status_code": 200 if i % 20 else 500, "duration_ms": 40 + (i % 50), "response_size": 500, "trace_id": f"trace-{i}"}
        for i in range(1000)
    ]
    started = time.perf_counter()
    response = _post_batch(owner_client, key["raw_key"], _batch("batch-load-00001", records))
    elapsed = time.perf_counter() - started
    assert response.status_code == 200, response.text
    assert response.json()["accepted"] == 1000
    assert elapsed < 15.0
    metrics = owner_client.get(f"/api/v1/projects/{project['id']}/metrics/timeseries?range=1h&source=real_traffic").json()
    assert metrics["summary"]["count"] == 1000
    assert metrics["summary"]["status_5xx"] == 50
