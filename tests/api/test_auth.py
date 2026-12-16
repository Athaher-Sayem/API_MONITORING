from fastapi.testclient import TestClient


def test_health_and_docs_available(client: TestClient):
    assert client.get("/healthz").json()["status"] == "ok"
    assert client.get("/readyz").json()["status"] == "ready"
    assert client.get("/api/docs").status_code == 200


def test_setup_locks_after_first_owner(client: TestClient):
    assert client.get("/api/v1/auth/setup-status").json() == {"needs_setup": True, "demo_mode": False}
    payload = {"name": "Owner", "email": "owner@example.com", "password": "correct horse battery"}
    first = client.post("/api/v1/auth/setup", json=payload)
    assert first.status_code == 201
    assert first.json()["user"]["role"] == "owner"
    assert first.json()["csrf_token"]
    assert client.get("/api/v1/auth/setup-status").json() == {"needs_setup": False, "demo_mode": False}
    second = client.post(
        "/api/v1/auth/setup",
        json={"name": "Other", "email": "other@example.com", "password": "correct horse battery"},
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "setup_complete"


def test_setup_rejects_weak_password_and_bad_email(client: TestClient):
    response = client.post(
        "/api/v1/auth/setup",
        json={"name": "Owner", "email": "not-an-email", "password": "short"},
    )
    assert response.status_code == 422


def test_login_me_logout_flow(owner_client: TestClient):
    me = owner_client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "owner@example.com"
    csrf = me.json()["csrf_token"]
    owner_client.post("/api/v1/auth/logout")
    assert owner_client.get("/api/v1/auth/me").status_code == 401
    login = owner_client.post(
        "/api/v1/auth/login",
        json={"email": "owner@example.com", "password": "correct horse battery"},
    )
    assert login.status_code == 200
    assert login.json()["csrf_token"] != csrf
    owner_client.headers.update({"X-CSRF-Token": login.json()["csrf_token"]})
    assert owner_client.post("/api/v1/auth/logout").status_code == 204


def test_csrf_header_required_for_cookie_mutations(owner_client: TestClient):
    owner_client.headers.pop("X-CSRF-Token", None)
    response = owner_client.post(
        "/api/v1/users", json={"name": "Viewer", "email": "v@example.com", "password": "correct horse battery", "role": "viewer"}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"


def test_role_matrix_and_audit(owner_client: TestClient):
    created = owner_client.post(
        "/api/v1/users",
        json={"name": "Viewer", "email": "viewer@example.com", "password": "correct horse battery", "role": "viewer"},
    )
    assert created.status_code == 201
    users = owner_client.get("/api/v1/users").json()["items"]
    assert {u["email"] for u in users} == {"owner@example.com", "viewer@example.com"}
    audit = owner_client.get("/api/v1/audit").json()["items"]
    assert any(item["action"] == "user.created" for item in audit)


def test_login_rate_limit(client: TestClient, owner_client: TestClient):
    owner_client.post("/api/v1/auth/logout")
    client.headers.pop("X-CSRF-Token", None)
    statuses = []
    for _ in range(7):
        r = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@example.com", "password": "wrong password"},
        )
        statuses.append(r.status_code)
    assert 429 in statuses


def test_public_branding_contains_no_secrets(owner_client: TestClient):
    response = owner_client.get("/api/v1/branding")
    assert response.status_code == 200
    payload = response.json()
    assert payload["product_name"] == "APIMon"
    assert "secret" not in response.text.lower()
    assert "password" not in response.text.lower()


def test_spa_fallback_and_login_page(owner_client: TestClient):
    response = owner_client.get("/login")
    assert response.status_code == 200
    assert "APIMon" in response.text
