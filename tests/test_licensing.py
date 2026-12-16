import importlib.util
from contextlib import contextmanager
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidSignature
from fastapi.testclient import TestClient

from apimon.core.config import Settings
from apimon.main import create_app

TOOL_PATH = Path(__file__).resolve().parent.parent / "tools" / "license-gen" / "license_gen.py"
_spec = importlib.util.spec_from_file_location("apimon_license_gen", TOOL_PATH)
license_gen = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(license_gen)


@contextmanager
def licensed_client(tmp_path: Path, public_key: str):
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key=None,
        enable_background=False,
        test_mode=False,
        license_public_key=public_key,
        base_url="http://testserver",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        setup = client.post(
            "/api/v1/auth/setup",
            json={"name": "Owner", "email": "owner@example.com", "password": "correct horse battery"},
        )
        assert setup.status_code == 201, setup.text
        client.headers.update({"X-CSRF-Token": setup.json()["csrf_token"]})
        yield client


def issue(private_key, public_key: str, **overrides) -> str:
    payload = license_gen.build_payload(
        customer_name=overrides.pop("customer_name", "Acme Corp"),
        customer_email=overrides.pop("customer_email", "ops@acme.com"),
        plan=overrides.pop("plan", "pro"),
        **overrides,
    )
    return license_gen.sign_payload(payload, private_key)


def test_generator_issue_and_verify_roundtrip(tmp_path: Path):
    private_key, public_key = license_gen.generate_keypair()
    key = license_gen.sign_payload(
        license_gen.build_payload(customer_name="Acme", customer_email="ops@acme.com", plan="pro"), private_key
    )
    payload = license_gen.verify_license(key, public_key)
    assert payload["customer_name"] == "Acme"
    assert payload["plan"] == "pro"
    assert payload["max_projects"] == 5
    assert payload["features"]["white_label"] is True
    other_private, other_public = license_gen.generate_keypair()
    with pytest.raises(InvalidSignature):
        license_gen.verify_license(key, other_public)

    # CLI keygen + issue + verify
    private_out = tmp_path / "private.key"
    public_out = tmp_path / "public.key"
    assert license_gen.main(["keygen", "--private-key-out", str(private_out), "--public-key-out", str(public_out)]) == 0
    assert private_out.exists() and public_out.exists()
    license_out = tmp_path / "acme.license"
    assert (
        license_gen.main(
            [
                "issue",
                "--private-key",
                str(private_out),
                "--customer",
                "CLI Customer",
                "--email",
                "cli@example.com",
                "--plan",
                "business",
                "--features",
                "sso,priority_support",
                "--support-until",
                "2027-12-31",
                "--out",
                str(license_out),
            ]
        )
        == 0
    )
    verified = license_gen.verify_license(license_out.read_text(encoding="utf-8"), public_out.read_text(encoding="utf-8"))
    assert verified["plan"] == "business"
    assert verified["max_projects"] == -1
    assert verified["support_expires_at"] == "2027-12-31"


def test_trial_status_and_install_validation(tmp_path: Path):
    private_key, public_key = license_gen.generate_keypair()
    with licensed_client(tmp_path, public_key) as client:
        status = client.get("/api/v1/license/status")
        assert status.status_code == 200, status.text
        data = status.json()
        assert data["status"] == "trial"
        assert data["plan"] == "trial"
        assert data["limits"] == {"max_projects": 1, "max_endpoints": 50, "max_sdk_apps": 1, "retention_days": 14}
        assert data["features"]["white_label"] is False
        assert data["public_key_configured"] is True
        assert 13 <= data["trial_days_remaining"] <= 14
        assert data["usage"] == {"projects": 0, "endpoints": 0, "sdk_apps": 0}

        invalid = client.post("/api/v1/license/install", json={"key": "not-a-license-key-at-all-123456"})
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "invalid_license"

        other_private, _ = license_gen.generate_keypair()
        wrong_key = issue(other_private, public_key, plan="pro")
        wrong = client.post("/api/v1/license/install", json={"key": wrong_key})
        assert wrong.status_code == 422

        pro_key = issue(private_key, public_key, plan="pro", customer_name="Pro Customer")
        installed = client.post("/api/v1/license/install", json={"key": pro_key})
        assert installed.status_code == 200, installed.text
        active = installed.json()
        assert active["status"] == "active"
        assert active["plan"] == "pro"
        assert active["customer_name"] == "Pro Customer"
        assert active["limits"] == {"max_projects": 5, "max_endpoints": 500, "max_sdk_apps": 5, "retention_days": 90}
        assert active["features"] == {"white_label": True, "api_access": True, "sso": False, "priority_support": False}
        # Stored status persists and is re-verified offline.
        again = client.get("/api/v1/license/status").json()
        assert again["status"] == "active" and again["plan"] == "pro"
        branding = client.get("/api/v1/branding").json()
        assert branding["license_status"] == "active"


def test_license_limits_block_additions_but_not_existing_monitoring(tmp_path: Path):
    private_key, public_key = license_gen.generate_keypair()
    starter_key = issue(
        private_key,
        public_key,
        plan="starter",
        max_projects=1,
        max_endpoints=2,
        max_sdk_apps=1,
        retention_days=7,
    )
    with licensed_client(tmp_path, public_key) as client:
        assert client.post("/api/v1/license/install", json={"key": starter_key}).status_code == 200
        project = client.post("/api/v1/projects", json={"name": "Limited API", "repo_url": "https://github.com/acme/limited"})
        assert project.status_code == 201, project.text
        project_id = project.json()["id"]
        blocked_project = client.post("/api/v1/projects", json={"name": "Second API", "repo_url": "https://github.com/acme/second"})
        assert blocked_project.status_code == 402
        assert blocked_project.json()["error"]["code"] == "license_limit_reached"
        assert blocked_project.json()["error"]["details"]["resource"] == "projects"

        e1 = client.post(f"/api/v1/projects/{project_id}/endpoints", json={"method": "GET", "path": "/one"})
        e2 = client.post(f"/api/v1/projects/{project_id}/endpoints", json={"method": "GET", "path": "/two"})
        assert e1.status_code == 201 and e2.status_code == 201
        blocked_endpoint = client.post(f"/api/v1/projects/{project_id}/endpoints", json={"method": "GET", "path": "/three"})
        assert blocked_endpoint.status_code == 402
        assert blocked_endpoint.json()["error"]["details"]["resource"] == "endpoints"
        # Existing endpoints still exist and are editable/runnable.
        assert client.get(f"/api/v1/endpoints/{e1.json()['id']}").status_code == 200
        assert client.patch(f"/api/v1/endpoints/{e1.json()['id']}", json={"name": "Still editable"}).status_code == 200

        key = client.post(f"/api/v1/projects/{project_id}/api-keys", json={"name": "SDK", "kind": "sdk"}).json()
        base_payload = {
            "client": {"app_name": "first-app", "language": "python"},
            "records": [{"method": "GET", "route": "/one", "status_code": 200, "duration_ms": 10}],
        }
        first = client.post("/ingest/v1/batch", json={**base_payload, "batch_id": "starter-batch-0001"}, headers={"X-API-Key": key["raw_key"]})
        assert first.status_code == 200, first.text
        second_app = client.post(
            "/ingest/v1/batch",
            json={**base_payload, "batch_id": "starter-batch-0002", "client": {"app_name": "second-app", "language": "node"}},
            headers={"X-API-Key": key["raw_key"]},
        )
        assert second_app.status_code == 402
        assert second_app.json()["error"]["code"] == "license_limit_reached"
        # Existing SDK app can keep sending.
        existing_app = client.post(
            "/ingest/v1/batch",
            json={**base_payload, "batch_id": "starter-batch-0003"},
            headers={"X-API-Key": key["raw_key"]},
        )
        assert existing_app.status_code == 200
        usage = client.get("/api/v1/license/status").json()["usage"]
        assert usage == {"projects": 1, "endpoints": 2, "sdk_apps": 1}


def test_white_label_gating_branding_assets_and_sanitization(tmp_path: Path):
    private_key, public_key = license_gen.generate_keypair()
    with licensed_client(tmp_path, public_key) as client:
        branding = client.get("/api/v1/settings/branding").json()
        assert branding["product_name"] == "APIMon"
        assert branding["white_label_allowed"] is False
        blocked_name = client.put(
            "/api/v1/settings/branding",
            json={"product_name": "Acme Monitor", "accent": "#112233", "accent_2": "#445566", "remove_powered_by": True},
        )
        assert blocked_name.status_code == 402
        assert blocked_name.json()["error"]["code"] == "license_feature_required"
        blocked_logo = client.post("/api/v1/settings/branding/logo", files={"file": ("logo.png", b"\x89PNG\r\n\x1a\nfake", "image/png")})
        assert blocked_logo.status_code == 402

        # Accent customization is allowed on every plan.
        accent_only = client.put(
            "/api/v1/settings/branding",
            json={"product_name": "APIMon", "accent": "#112233", "accent_2": "#445566", "remove_powered_by": False},
        )
        assert accent_only.status_code == 200, accent_only.text
        assert accent_only.json()["accent"] == "#112233"
        public_trial = client.get("/api/v1/branding").json()
        assert public_trial["product_name"] == "APIMon"
        assert public_trial["powered_by"] is True
        assert public_trial["accent"] == "#112233"
        assert public_trial["license_status"] == "trial"

        pro_key = issue(private_key, public_key, plan="pro")
        assert client.post("/api/v1/license/install", json={"key": pro_key}).status_code == 200
        updated = client.put(
            "/api/v1/settings/branding",
            json={"product_name": "Acme Status", "accent": "#0f766e", "accent_2": "#14b8a6", "remove_powered_by": True},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["product_name"] == "Acme Status"
        assert updated.json()["white_label_allowed"] is True

        png = b"\x89PNG\r\n\x1a\n" + b"fake-png-bytes"
        logo = client.post("/api/v1/settings/branding/logo", files={"file": ("logo.png", png, "image/png")})
        assert logo.status_code == 200, logo.text
        logo_url = logo.json()["logo_url"]
        assert logo_url.startswith("/api/v1/branding/logo")
        asset = client.get(logo_url)
        assert asset.status_code == 200
        assert asset.headers["content-type"].startswith("image/png")
        assert asset.content == png

        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><rect width="10" height="10" onclick="steal()"/></svg>'
        favicon = client.post("/api/v1/settings/branding/favicon", files={"file": ("favicon.svg", svg, "image/svg+xml")})
        assert favicon.status_code == 200, favicon.text
        favicon_url = favicon.json()["favicon_url"]
        favicon_asset = client.get(favicon_url)
        assert favicon_asset.status_code == 200
        text = favicon_asset.text
        assert "<script" not in text.lower()
        assert "onclick" not in text.lower()
        assert "<rect" in text

        wrong_type = client.post("/api/v1/settings/branding/logo", files={"file": ("notes.txt", b"hello", "text/plain")})
        assert wrong_type.status_code == 400
        too_large = client.post("/api/v1/settings/branding/logo", files={"file": ("big.png", b"0" * (512 * 1024 + 10), "image/png")})
        assert too_large.status_code == 413
        bad_color = client.put(
            "/api/v1/settings/branding",
            json={"product_name": "Acme", "accent": "red", "accent_2": "#445566", "remove_powered_by": False},
        )
        assert bad_color.status_code == 422

        public = client.get("/api/v1/branding").json()
        assert public["product_name"] == "Acme Status"
        assert public["powered_by"] is False
        assert public["logo_url"] == logo_url
        assert public["favicon_url"] == favicon_url
        assert public["license_status"] == "active"


def test_expired_trial_blocks_additions_but_keeps_existing_data(tmp_path: Path):
    _, public_key = license_gen.generate_keypair()
    with licensed_client(tmp_path, public_key) as client:
        project = client.post("/api/v1/projects", json={"name": "Trial API", "repo_url": "https://github.com/acme/trial"}).json()
        # Simulate an expired trial by rewriting trial started date in the database via the app state.
        client.app.state.settings.trial_days = -30
        status = client.get("/api/v1/license/status").json()
        assert status["status"] == "expired"
        assert status["trial_days_remaining"] == 0
        blocked = client.post(f"/api/v1/projects/{project['id']}/endpoints", json={"method": "GET", "path": "/new"})
        assert blocked.status_code == 402
        assert client.get(f"/api/v1/projects/{project['id']}").status_code == 200
