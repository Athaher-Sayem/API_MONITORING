import json
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient


class Handler(BaseHTTPRequestHandler):
    calls: list = []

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
        body = self.rfile.read(length)
        type(self).calls.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        self._send(200, {"received": True})


@pytest.fixture
def live_server():
    Handler.calls = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def setup_project(client: TestClient, api_url: str, *, channel: bool = True):
    client.app.state.settings.ssrf_allowlist = ["127.0.0.0/8"]
    project = client.post(
        "/api/v1/projects",
        json={"name": "Orders API", "repo_url": "https://github.com/acme/orders-api", "base_url": api_url},
    )
    assert project.status_code == 201, project.text
    project = project.json()
    channel_data = None
    if channel:
        created = client.post(
            f"/api/v1/projects/{project['id']}/alert-channels",
            json={
                "name": "Ops Hook",
                "channel_type": "webhook",
                "config": {
                    "url": api_url + "/hook",
                    "hmac_secret": "top-secret-hmac",
                    "headers": {"X-Custom": "abc"},
                    "max_attempts": 2,
                    "backoff_seconds": 1,
                    "timeout_s": 2,
                },
            },
        )
        assert created.status_code == 201, created.text
        channel_data = created.json()
    return project, channel_data


def add_endpoint(client: TestClient, project_id: str, path: str = "/ok"):
    response = client.post(f"/api/v1/projects/{project_id}/endpoints", json={"method": "GET", "path": path})
    assert response.status_code == 201, response.text
    return response.json()


def test_alert_rules_channels_hygiene_and_secret_masking(owner_client: TestClient, live_server: str):
    project, channel = setup_project(owner_client, live_server)
    rules = owner_client.get(f"/api/v1/projects/{project['id']}/alert-rules").json()["items"]
    assert {r["rule_type"] for r in rules} == {"down", "recovered"}
    assert "top-secret-hmac" not in json.dumps(channel)
    assert channel["config"]["hmac_configured"] is True
    assert "X-Custom" in channel["config"]["header_names"]

    channels = owner_client.get(f"/api/v1/projects/{project['id']}/alert-channels")
    assert channels.status_code == 200
    assert "top-secret-hmac" not in channels.text

    created_rule = owner_client.post(
        f"/api/v1/projects/{project['id']}/alert-rules",
        json={
            "name": "Slow checkout",
            "rule_type": "latency",
            "severity": "warning",
            "scope_type": "project",
            "params": {"threshold_ms": 800, "cooldown_minutes": 5},
            "channel_ids": [channel["id"]],
        },
    )
    assert created_rule.status_code == 201, created_rule.text
    rule = created_rule.json()
    assert rule["params"]["threshold_ms"] == 800
    patched = owner_client.patch(f"/api/v1/alert-rules/{rule['id']}", json={"severity": "critical", "is_enabled": False})
    assert patched.status_code == 200
    assert patched.json()["severity"] == "critical"
    assert patched.json()["is_enabled"] is False
    assert owner_client.delete(f"/api/v1/alert-rules/{rule['id']}").status_code == 204
    assert owner_client.get(f"/api/v1/alert-rules/{rule['id']}").status_code == 404

    tested = owner_client.post(f"/api/v1/alert-channels/{channel['id']}/test")
    assert tested.status_code == 200, tested.text
    assert tested.json()["success"] is True
    call = Handler.calls[-1]
    assert call["path"] == "/hook"
    assert call["headers"]["x-apimon-event"] == "test"
    assert call["headers"]["x-custom"] == "abc"
    assert call["headers"]["x-apimon-signature"].startswith("sha256=")
    assert "top-secret-hmac" not in tested.text

    hygiene = owner_client.get(f"/api/v1/projects/{project['id']}/alert-hygiene").json()
    assert hygiene["quiet_hours_enabled"] is False
    updated = owner_client.put(
        f"/api/v1/projects/{project['id']}/alert-hygiene",
        json={"quiet_hours_enabled": True, "quiet_hours_start": "22:00", "quiet_hours_end": "07:00", "cooldown_minutes": 5, "escalate_after_minutes": 10},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["cooldown_minutes"] == 5
    assert updated.json()["escalate_after_minutes"] == 10
    bad = owner_client.put(f"/api/v1/projects/{project['id']}/alert-hygiene", json={"quiet_hours_start": "25:99"})
    assert bad.status_code == 422


def test_incident_lifecycle_notes_mute_and_delivery_history(owner_client: TestClient, live_server: str):
    project, channel = setup_project(owner_client, live_server)
    endpoint = add_endpoint(owner_client, project["id"], "/ok")

    first_ok = owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run")
    assert first_ok.status_code == 200, first_ok.text
    assert first_ok.json()["success"] is True
    assert owner_client.get(f"/api/v1/endpoints/{endpoint['id']}").json()["status"] == "healthy"

    patched = owner_client.patch(f"/api/v1/endpoints/{endpoint['id']}", json={"url_override": live_server + "/fail"})
    assert patched.status_code == 200, patched.text

    one = owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run").json()
    assert one["success"] is False
    assert owner_client.get(f"/api/v1/endpoints/{endpoint['id']}").json()["status"] == "degraded"
    assert owner_client.get(f"/api/v1/projects/{project['id']}/incidents").json()["total"] == 0

    two = owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run").json()
    assert two["success"] is False
    endpoint_detail = owner_client.get(f"/api/v1/endpoints/{endpoint['id']}").json()
    assert endpoint_detail["status"] == "down"
    assert endpoint_detail["consecutive_failures"] == 2

    incidents = owner_client.get(f"/api/v1/projects/{project['id']}/incidents?status=open").json()
    assert incidents["total"] == 1
    incident = incidents["items"][0]
    assert incident["status"] == "ongoing"
    assert incident["severity"] == "critical"
    assert incident["endpoint_count"] == 1
    assert incident["endpoints"][0]["endpoint_id"] == endpoint["id"]

    detail = owner_client.get(f"/api/v1/incidents/{incident['id']}").json()
    assert [e["event_type"] for e in detail["events"]][0] == "detected"
    assert any(e["event_type"] == "detected" for e in detail["events"])

    deliveries = owner_client.get(f"/api/v1/projects/{project['id']}/alert-deliveries").json()
    assert deliveries["total"] == 1
    delivery = deliveries["items"][0]
    assert delivery["event_type"] == "down"
    assert delivery["status"] == "pending"
    assert delivery["channel_id"] == channel["id"]
    assert delivery["channel_name"] == "Ops Hook"
    assert delivery["incident_id"] == incident["id"]

    retried = owner_client.post(f"/api/v1/alert-deliveries/{delivery['id']}/retry")
    assert retried.status_code == 200
    assert retried.json()["status"] == "pending"

    ack = owner_client.post(f"/api/v1/incidents/{incident['id']}/acknowledge")
    assert ack.status_code == 200, ack.text
    assert ack.json()["status"] == "acknowledged"
    assert ack.json()["acknowledged_at"] is not None

    note = owner_client.post(f"/api/v1/incidents/{incident['id']}/notes", json={"body": "Rolling back the bad deploy."})
    assert note.status_code == 201, note.text
    assert note.json()["notes"][-1]["body"] == "Rolling back the bad deploy."
    assert note.json()["notes"][-1]["author_name"] == "Owner"

    muted = owner_client.post(f"/api/v1/incidents/{incident['id']}/mute", json={"minutes": 30})
    assert muted.status_code == 200
    assert muted.json()["is_muted"] is True
    assert muted.json()["muted_until"] is not None

    resolved = owner_client.post(f"/api/v1/incidents/{incident['id']}/resolve")
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolved_at"] is not None
    assert resolved.json()["ended_at"] is not None
    assert any(e["event_type"] == "resolved" for e in resolved.json()["events"])

    summary = owner_client.get(f"/api/v1/projects/{project['id']}/incidents/summary").json()
    assert summary["resolved"] == 1
    assert summary["ongoing"] == 0
    assert "mttr_minutes" in summary
    assert "incident_frequency_per_day" in summary


def test_automatic_recovery_resolves_incident_and_sends_recovery_alert(owner_client: TestClient, live_server: str):
    project, _ = setup_project(owner_client, live_server)
    endpoint = add_endpoint(owner_client, project["id"], "/ok")
    owner_client.patch(f"/api/v1/endpoints/{endpoint['id']}", json={"url_override": live_server + "/fail"})
    owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run")
    owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run")
    incident = owner_client.get(f"/api/v1/projects/{project['id']}/incidents?status=open").json()["items"][0]

    owner_client.patch(f"/api/v1/endpoints/{endpoint['id']}", json={"url_override": live_server + "/ok"})
    owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run")
    still_down = owner_client.get(f"/api/v1/endpoints/{endpoint['id']}").json()
    assert still_down["status"] == "down"
    assert owner_client.get(f"/api/v1/incidents/{incident['id']}").json()["status"] == "ongoing"

    owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run")
    recovered = owner_client.get(f"/api/v1/endpoints/{endpoint['id']}").json()
    assert recovered["status"] == "healthy"
    incident_after = owner_client.get(f"/api/v1/incidents/{incident['id']}").json()
    assert incident_after["status"] == "resolved"
    assert any(e["event_type"] == "recovered" for e in incident_after["events"])
    deliveries = owner_client.get(f"/api/v1/projects/{project['id']}/alert-deliveries").json()["items"]
    assert [d["event_type"] for d in deliveries].count("recovered") == 1
    assert [d["event_type"] for d in deliveries].count("down") == 1


def test_maintenance_window_suppresses_checks_alerts_and_uptime(owner_client: TestClient, live_server: str):
    project, _ = setup_project(owner_client, live_server)
    endpoint = add_endpoint(owner_client, project["id"], "/ok")
    owner_client.patch(f"/api/v1/endpoints/{endpoint['id']}", json={"url_override": live_server + "/fail"})
    now = datetime.now(UTC)
    window = owner_client.post(
        f"/api/v1/projects/{project['id']}/maintenance",
        json={
            "name": "Release 2.4",
            "starts_at": (now - timedelta(hours=1)).isoformat(),
            "ends_at": (now + timedelta(hours=1)).isoformat(),
            "recurrence": "none",
            "timezone": "UTC",
            "scope_type": "project",
            "suppress_alerts": True,
        },
    )
    assert window.status_code == 201, window.text
    window_data = window.json()
    assert window_data["is_active"] is True
    assert window_data["affected_count"] == 1
    assert window_data["affected_endpoints"][0]["id"] == endpoint["id"]
    preview = owner_client.get(f"/api/v1/maintenance/{window_data['id']}/preview").json()
    assert preview["total"] == 1

    run1 = owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run").json()
    assert run1["in_maintenance"] is True
    assert run1["success"] is False
    run2 = owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run").json()
    assert run2["in_maintenance"] is True

    assert owner_client.get(f"/api/v1/endpoints/{endpoint['id']}").json()["status"] == "unknown"
    assert owner_client.get(f"/api/v1/projects/{project['id']}/incidents").json()["total"] == 0
    assert owner_client.get(f"/api/v1/projects/{project['id']}/alert-deliveries").json()["total"] == 0
    series = owner_client.get(f"/api/v1/projects/{project['id']}/metrics/timeseries?range=1h").json()
    assert sum(point["count"] for point in series["series"]) == 0
    history = owner_client.get(f"/api/v1/endpoints/{endpoint['id']}/results?range=1h").json()
    assert history["total"] == 2
    assert all(item["in_maintenance"] is True for item in history["items"])

    deleted = owner_client.delete(f"/api/v1/maintenance/{window_data['id']}")
    assert deleted.status_code == 204
    owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run")
    owner_client.post(f"/api/v1/endpoints/{endpoint['id']}/run")
    assert owner_client.get(f"/api/v1/projects/{project['id']}/incidents").json()["total"] == 1
    assert owner_client.get(f"/api/v1/projects/{project['id']}/alert-deliveries").json()["total"] == 1


def test_rule_scope_must_belong_to_project(owner_client: TestClient, live_server: str):
    project_a, _ = setup_project(owner_client, live_server, channel=False)
    project_b, _ = setup_project(owner_client, live_server, channel=False)
    endpoint_b = add_endpoint(owner_client, project_b["id"], "/foreign")
    bad = owner_client.post(
        f"/api/v1/projects/{project_a['id']}/alert-rules",
        json={
            "name": "Cross project",
            "rule_type": "down",
            "severity": "critical",
            "scope_type": "endpoint",
            "scope_id": endpoint_b["id"],
            "params": {},
        },
    )
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "invalid_scope"
    missing_scope = owner_client.post(
        f"/api/v1/projects/{project_a['id']}/alert-rules",
        json={"name": "No scope", "rule_type": "down", "scope_type": "service", "params": {}},
    )
    assert missing_scope.status_code == 422
