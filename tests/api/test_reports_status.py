import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def do_GET(self):  # noqa: N802
        body = b'{"ok":true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def ok_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _project(client: TestClient, url: str):
    client.app.state.settings.ssrf_allowlist = ["127.0.0.0/8"]
    project = client.post(
        "/api/v1/projects",
        json={"name": "Reports API", "repo_url": "https://github.com/acme/reports-api", "base_url": url},
    ).json()
    endpoint = client.post(f"/api/v1/projects/{project['id']}/endpoints", json={"method": "GET", "path": "/ok"}).json()
    assert client.post(f"/api/v1/endpoints/{endpoint['id']}/run").status_code == 200
    return project, endpoint


def test_project_report_summary_csv_and_pdf(owner_client: TestClient, ok_server: str):
    project, _ = _project(owner_client, ok_server)
    summary = owner_client.get(f"/api/v1/projects/{project['id']}/reports/summary?range=7d")
    assert summary.status_code == 200, summary.text
    report = summary.json()
    assert report["project"]["name"] == "Reports API"
    assert report["sla_target"] == 99.9
    assert report["summary"]["count"] == 1
    assert len(report["rows"]) == 1
    row = report["rows"][0]
    assert row["method"] == "GET" and row["path"] == "/ok"
    assert row["sla_met"] is True
    assert report["series"]

    csv = owner_client.get(f"/api/v1/projects/{project['id']}/reports/export.csv?range=7d")
    assert csv.status_code == 200
    assert "text/csv" in csv.headers["content-type"]
    assert "/ok" in csv.text and "GET" in csv.text

    pdf = owner_client.get(f"/api/v1/projects/{project['id']}/reports/export.pdf?range=7d")
    assert pdf.status_code == 200, pdf.text[:200]
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content.startswith(b"%PDF")
    assert len(pdf.content) > 1000


def test_report_schedule_upsert_and_validation(owner_client: TestClient, ok_server: str):
    project, _ = _project(owner_client, ok_server)
    initial = owner_client.get(f"/api/v1/projects/{project['id']}/report-schedule").json()
    assert initial["is_enabled"] is False
    assert initial["frequency"] == "weekly"
    missing = owner_client.put(
        f"/api/v1/projects/{project['id']}/report-schedule",
        json={"frequency": "weekly", "recipients": [], "is_enabled": True},
    )
    assert missing.status_code == 422
    saved = owner_client.put(
        f"/api/v1/projects/{project['id']}/report-schedule",
        json={"frequency": "daily", "recipients": ["ops@example.com"], "is_enabled": True},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["frequency"] == "daily"
    again = owner_client.get(f"/api/v1/projects/{project['id']}/report-schedule").json()
    assert again["recipients"] == ["ops@example.com"]


def test_system_backup_downloads_sqlite_database(owner_client: TestClient):
    response = owner_client.get("/api/v1/system/backup")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/octet-stream")
    assert "attachment" in response.headers["content-disposition"]
    assert response.content.startswith(b"SQLite format 3\x00")
    assert len(response.content) > 10000


def test_public_status_page_toggle_and_payload(owner_client: TestClient, ok_server: str):
    project, _ = _project(owner_client, ok_server)
    initial = owner_client.get(f"/api/v1/projects/{project['id']}/status-page").json()
    assert initial["enabled"] is False
    disabled = owner_client.get(f"/api/v1/public/status/{project['id']}")
    assert disabled.status_code == 404
    assert disabled.json()["error"]["code"] == "status_page_disabled"

    enabled = owner_client.put(f"/api/v1/projects/{project['id']}/status-page", json={"enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["enabled"] is True

    public = owner_client.get(f"/api/v1/public/status/{project['id']}")
    assert public.status_code == 200, public.text
    payload = public.json()
    assert payload["project"]["name"] == "Reports API"
    assert payload["overall_status"] == "operational"
    assert len(payload["services"]) == 1
    service = payload["services"][0]
    assert service["name"] == "Reports API"
    assert service["status"] == "operational"
    assert len(service["days"]) == 90
    assert service["days"][-1]["status"] == "operational"
    assert service["uptime_percent"] == 100.0
    assert payload["incidents"] == []
    assert payload["branding"]["product_name"] == "APIMon"
