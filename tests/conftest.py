from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apimon.core.config import Settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        enable_background=False,
        secret_key=None,
        license_public_key=None,
        test_mode=True,
    )


@pytest.fixture
def app(settings: Settings):
    from apimon.main import create_app

    return create_app(settings)


@pytest.fixture
def client(app):
    with TestClient(app) as client:
        yield client


@pytest.fixture
def owner_client(client: TestClient):
    response = client.post(
        "/api/v1/auth/setup",
        json={"name": "Owner", "email": "owner@example.com", "password": "correct horse battery"},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    client.headers.update({"X-CSRF-Token": data["csrf_token"]})
    return client
