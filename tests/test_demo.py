from pathlib import Path

from fastapi.testclient import TestClient

from apimon.core.config import Settings
from apimon.main import create_app


def test_demo_mode_seeds_dataset_and_auto_login(owner_client: TestClient):
    denied = owner_client.post("/api/v1/auth/demo-login")
    assert denied.status_code == 409


def test_demo_workspace_end_to_end(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "demo",
        secret_key=None,
        demo_mode=True,
        enable_background=False,
        base_url="http://127.0.0.1:8090",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        status = client.get("/api/v1/auth/setup-status").json()
        assert status == {"needs_setup": False, "demo_mode": True}
        login = client.post("/api/v1/auth/demo-login")
        assert login.status_code == 200, login.text
        assert login.json()["user"]["email"] == "demo@apimon.local"
        assert login.json()["user"]["role"] == "owner"
        client.headers.update({"X-CSRF-Token": login.json()["csrf_token"]})
        assert client.get("/api/v1/auth/me").status_code == 200

        projects = client.get("/api/v1/projects").json()
        assert projects["total"] == 1
        project = projects["items"][0]
        assert project["is_demo"] is True
        assert project["name"] == "Northwind Commerce API"
        assert project["endpoint_count"] == 60
        assert project["service_count"] == 4

        overview = client.get(f"/api/v1/projects/{project['id']}/overview?range=24h").json()
        assert overview["status"] == "partial_degradation"
        assert overview["status_counts"]["total"] == 60
        assert overview["status_counts"]["healthy"] > 30
        assert overview["status_counts"]["paused"] > 10
        assert overview["summary"]["count"] > 0
        assert len(overview["series"]) > 0
        assert overview["open_incidents"] == 1

        endpoints = client.get(f"/api/v1/projects/{project['id']}/endpoints?page_size=500").json()
        assert endpoints["total"] == 60
        assert any(item["is_paused"] for item in endpoints["items"])
        assert any(item["status"] == "degraded" for item in endpoints["items"])

        incidents = client.get(f"/api/v1/projects/{project['id']}/incidents?page_size=100").json()
        assert incidents["total"] == 5
        assert sum(1 for i in incidents["items"] if i["status"] == "resolved") == 4
        summary = client.get(f"/api/v1/projects/{project['id']}/incidents/summary").json()
        assert summary["ongoing"] == 1 and summary["resolved"] == 4 and summary["mttr_minutes"] > 0

        rules = client.get(f"/api/v1/projects/{project['id']}/alert-rules").json()["items"]
        assert len(rules) == 3
        channels = client.get(f"/api/v1/projects/{project['id']}/alert-channels").json()["items"]
        assert len(channels) == 2
        deliveries = client.get(f"/api/v1/projects/{project['id']}/alert-deliveries?page_size=100").json()
        assert deliveries["total"] >= 7
        assert "demo-hmac-secret" not in client.get(f"/api/v1/projects/{project['id']}/alert-channels").text

        report = client.get(f"/api/v1/projects/{project['id']}/reports/summary?range=30d").json()
        assert len(report["rows"]) == 60
        assert report["summary"]["count"] > 0

        detail = client.get(f"/api/v1/endpoints/{overview['slowest'][0]['endpoint_id']}/results?range=1h").json()
        assert detail["total"] >= 1
