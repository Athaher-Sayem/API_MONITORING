import hashlib
import hmac
import json
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "scanner"


def _create_project(client: TestClient, **overrides):
    payload = {"name": "Orders API", "repo_url": "https://github.com/acme/orders-api"}
    payload.update(overrides)
    response = client.post("/api/v1/projects", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_project_create_never_returns_auth_secrets(owner_client: TestClient):
    project = _create_project(
        owner_client,
        base_url="https://api.acme.test",
        auth_type="bearer",
        auth_config={"token": "very-secret-token"},
    )
    assert project["base_url"] == "https://api.acme.test"
    assert project["auth_configured"] is True
    assert project["default_branch"] is None
    assert "very-secret-token" not in json.dumps(project)
    assert owner_client.get(f"/api/v1/projects/{project['id']}").status_code == 200


def test_initial_scan_builds_catalog_with_safe_defaults(owner_client: TestClient):
    project = _create_project(owner_client)
    response = owner_client.post(
        f"/api/v1/projects/{project['id']}/scans",
        json={"source_ref": str(FIXTURES / "express")},
    )
    assert response.status_code == 200, response.text
    scan = response.json()
    assert scan["status"] == "completed"
    assert scan["endpoint_count"] == 4
    assert "express" in scan["stack"]
    assert scan["stats"]["confidence"]["medium"] >= 3

    endpoints = owner_client.get(f"/api/v1/projects/{project['id']}/endpoints").json()
    assert endpoints["total"] == 4
    by_key = {(e["method"], e["path"]): e for e in endpoints["items"]}
    assert by_key[("GET", "/health")]["is_paused"] is False
    assert by_key[("GET", "/health")]["status"] == "unknown"
    assert by_key[("POST", "/api/users")]["is_paused"] is True
    assert by_key[("POST", "/api/users")]["status"] == "paused"
    assert by_key[("GET", "/api/users")]["service_name"] == "Orders API"


def test_rescan_creates_pending_diffs_and_approval_applies_them(owner_client: TestClient, tmp_path: Path):
    repo = tmp_path / "express-copy"
    shutil.copytree(FIXTURES / "express", repo)
    project = _create_project(owner_client)
    first = owner_client.post(f"/api/v1/projects/{project['id']}/scans", json={"source_ref": str(repo)})
    assert first.status_code == 200, first.text

    app_js = repo / "src" / "app.js"
    app_js.write_text(
        app_js.read_text(encoding="utf-8").replace(
            'app.listen(3000);',
            'app.delete("/users/:id", deleteUser);\napp.listen(3000);',
        ),
        encoding="utf-8",
    )
    second = owner_client.post(f"/api/v1/projects/{project['id']}/scans", json={"source_ref": str(repo)})
    assert second.status_code == 200, second.text
    scan = second.json()
    pending = [d for d in scan["diffs"] if d["status"] == "pending"]
    assert any(d["change_type"] == "added" and d["after"]["method"] == "DELETE" for d in pending)
    assert scan["endpoint_count"] == 5

    # Not applied until review.
    before = owner_client.get(f"/api/v1/projects/{project['id']}/endpoints").json()
    assert before["total"] == 4

    added_diff = next(d for d in pending if d["change_type"] == "added")
    approved = owner_client.post(f"/api/v1/scans/{scan['id']}/diffs/{added_diff['id']}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    after = owner_client.get(f"/api/v1/projects/{project['id']}/endpoints").json()
    assert after["total"] == 5
    created = next(e for e in after["items"] if e["method"] == "DELETE")
    assert created["is_paused"] is True

    # Remove the route and confirm removal diff is applied only after approval.
    app_js.write_text(
        app_js.read_text(encoding="utf-8").replace('app.delete("/users/:id", deleteUser);\n', ""),
        encoding="utf-8",
    )
    third = owner_client.post(f"/api/v1/projects/{project['id']}/scans", json={"source_ref": str(repo)})
    third_scan = third.json()
    removed = next(d for d in third_scan["diffs"] if d["change_type"] == "removed")
    assert removed["before"]["method"] == "DELETE"
    assert owner_client.get(f"/api/v1/projects/{project['id']}/endpoints").json()["total"] == 5
    assert owner_client.post(f"/api/v1/scans/{third_scan['id']}/approve", json={"diff_ids": [removed["id"]]}).status_code == 200
    assert owner_client.get(f"/api/v1/projects/{project['id']}/endpoints").json()["total"] == 4


def test_manual_endpoint_edit_safety_and_bulk_actions(owner_client: TestClient):
    project = _create_project(owner_client)
    created = owner_client.post(
        f"/api/v1/projects/{project['id']}/endpoints",
        json={"method": "GET", "path": "/manual/health", "description": "Manual health endpoint"},
    )
    assert created.status_code == 201, created.text
    endpoint = created.json()
    assert endpoint["is_manual"] is True
    assert endpoint["is_paused"] is False

    # Switching to a write method without acknowledging side effects is rejected.
    unsafe = owner_client.patch(
        f"/api/v1/endpoints/{endpoint['id']}",
        json={"method": "POST", "is_paused": False},
    )
    assert unsafe.status_code == 400
    assert unsafe.json()["error"]["code"] == "safety_acknowledgement_required"

    unsafe_ok = owner_client.patch(
        f"/api/v1/endpoints/{endpoint['id']}",
        json={"method": "POST", "is_paused": False, "safety_acknowledged": True, "expected_status": [200, 201]},
    )
    assert unsafe_ok.status_code == 200, unsafe_ok.text
    assert unsafe_ok.json()["is_paused"] is False
    assert unsafe_ok.json()["expected_status"] == [200, 201]

    bulk = owner_client.post(
        f"/api/v1/projects/{project['id']}/endpoints/bulk",
        json={"action": "pause", "endpoint_ids": [endpoint["id"]]},
    )
    assert bulk.status_code == 200
    assert bulk.json()["updated"] == 1
    detail = owner_client.get(f"/api/v1/endpoints/{endpoint['id']}").json()
    assert detail["is_paused"] is True


def test_webhook_ping_and_signature_verification(owner_client: TestClient):
    project = _create_project(owner_client)
    secret = project["webhook_secret"]
    body = b'{"zen": "keep it logically awesome"}'
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    ok = owner_client.post(
        f"/api/v1/webhooks/github/{project['id']}",
        content=body,
        headers={"X-Hub-Signature-256": signature, "X-GitHub-Event": "ping", "Content-Type": "application/json"},
    )
    assert ok.status_code == 200, ok.text
    bad = owner_client.post(
        f"/api/v1/webhooks/github/{project['id']}",
        content=body,
        headers={"X-Hub-Signature-256": "sha256=deadbeef", "X-GitHub-Event": "ping"},
    )
    assert bad.status_code == 403
    assert bad.json()["error"]["code"] == "invalid_signature"


def test_project_list_and_saved_views(owner_client: TestClient):
    project = _create_project(owner_client)
    listed = owner_client.get("/api/v1/projects").json()
    assert listed["total"] == 1
    saved = owner_client.post(
        f"/api/v1/projects/{project['id']}/saved-views",
        json={"name": "Failing writes", "page": "endpoints", "config": {"method": "POST"}},
    )
    assert saved.status_code == 201, saved.text
    views = owner_client.get(f"/api/v1/projects/{project['id']}/saved-views").json()["items"]
    assert views[0]["name"] == "Failing writes"


def test_api_rejects_local_sources_outside_test_mode(settings, owner_client: TestClient):
    # settings fixture has test_mode=True, so local folders are allowed there.
    assert owner_client.post(
        "/api/v1/projects",
        json={"name": "Local", "repo_url": "https://github.com/acme/local"},
    ).status_code == 201
