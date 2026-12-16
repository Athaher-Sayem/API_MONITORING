import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def _send(self, status, body):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/fail"):
            self._send(503, {"ok": False})
        else:
            self._send(200, {"ok": True, "status": "healthy"})

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self._send(201, {"created": True})


@pytest.fixture(scope="module")
def api_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _setup_project(client: TestClient, api_url: str):
    client.app.state.settings.ssrf_allowlist = ["127.0.0.0/8"]
    project = client.post(
        "/api/v1/projects",
        json={"name": "Live API", "repo_url": "https://github.com/acme/live", "base_url": api_url},
    )
    assert project.status_code == 201, project.text
    return project.json()


def _manual_endpoint(client: TestClient, project_id: str, **overrides):
    payload = {"method": "GET", "path": "/ok"}
    payload.update(overrides)
    response = client.post(f"/api/v1/projects/{project_id}/endpoints", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_run_check_now_history_metrics_and_csv(owner_client: TestClient, api_url: str):
    project = _setup_project(owner_client, api_url)
    endpoint = _manual_endpoint(owner_client, project["id"])

    run = owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run")
    assert run.status_code == 200, run.text
    outcome = run.json()
    assert outcome["success"] is True
    assert outcome["status_code"] == 200
    assert outcome["ttfb_ms"] is not None
    assert outcome["result_id"]

    detail = owner_client.get(f"/api/v1/endpoints/{endpoint['id']}").json()
    assert detail["status"] == "healthy"
    assert detail["last_status_code"] == 200
    assert detail["last_latency_ms"] is not None

    history = owner_client.get(f"/api/v1/endpoints/{endpoint['id']}/results?range=1h").json()
    assert history["total"] == 1
    item = history["items"][0]
    assert item["status_code"] == 200
    assert item["source"] == "active"
    assert "total_ms" in item and "timings" in item

    metrics = owner_client.get(f"/api/v1/endpoints/{endpoint['id']}/metrics?range=1h").json()
    assert metrics["summary"]["count"] == 1
    assert metrics["summary"]["uptime_percent"] == 100.0
    assert 0.0 < metrics["summary"]["apdex"] <= 1.0
    assert metrics["summary"]["anomaly"] is False
    assert len(metrics["series"]) >= 1
    assert metrics["series"][0]["count"] == 1

    ts = owner_client.get(f"/api/v1/projects/{project['id']}/metrics/timeseries?range=1h").json()
    assert ts["resolution"] == "1m"
    assert sum(point["count"] for point in ts["series"]) == 1

    csv = owner_client.get(f"/api/v1/endpoints/{endpoint['id']}/results.csv?range=1h")
    assert csv.status_code == 200
    assert "text/csv" in csv.headers["content-type"]
    assert "attachment" in csv.headers["content-disposition"]
    assert "status_code" in csv.text
    assert ",200," in csv.text


def test_failed_check_marks_endpoint_and_blocks_metadata_target(owner_client: TestClient, api_url: str):
    project = _setup_project(owner_client, api_url)
    failing = _manual_endpoint(owner_client, project["id"], path="/fail")
    run = owner_client.post(f"/api/v1/endpoints/{failing['id']}/run").json()
    assert run["success"] is False
    assert run["error_type"] == "unexpected_status"
    # Incident state machine: one failure degrades, N=2 consecutive failures is down.
    assert owner_client.get(f"/api/v1/endpoints/{failing['id']}").json()["status"] == "degraded"
    owner_client.post(f"/api/v1/endpoints/{failing['id']}/run")
    assert owner_client.get(f"/api/v1/endpoints/{failing['id']}").json()["status"] == "down"

    metadata = _manual_endpoint(
        owner_client,
        project["id"],
        path="/metadata",
        name="Metadata probe",
    )
    owner_client.patch(
        f"/api/v1/endpoints/{metadata['id']}",
        json={"url_override": "http://169.254.169.254/latest/meta-data/"},
    )
    blocked = owner_client.post(f"/api/v1/endpoints/{metadata['id']}/run").json()
    assert blocked["success"] is False
    assert blocked["error_type"] == "blocked_ssrf"
    assert blocked["status_code"] is None


def test_manual_run_of_write_endpoint_requires_acknowledgement(owner_client: TestClient, api_url: str):
    project = _setup_project(owner_client, api_url)
    endpoint = _manual_endpoint(owner_client, project["id"], method="POST", path="/create")
    refused = owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run")
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "safety_acknowledgement_required"

    patched = owner_client.patch(
        f"/api/v1/endpoints/{endpoint['id']}",
        json={"is_paused": False, "safety_acknowledged": True, "expected_status": [201]},
    )
    assert patched.status_code == 200, patched.text
    ran = owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run")
    assert ran.status_code == 200, ran.text
    assert ran.json()["status_code"] == 201
    assert ran.json()["success"] is True


def test_custom_range_and_invalid_range(owner_client: TestClient, api_url: str):
    project = _setup_project(owner_client, api_url)
    bad = owner_client.get(f"/api/v1/projects/{project['id']}/metrics/timeseries?range=banana")
    assert bad.status_code == 422
    good = owner_client.get(f"/api/v1/projects/{project['id']}/metrics/timeseries?range=7d")
    assert good.status_code == 200
    assert good.json()["resolution"] == "1d"
