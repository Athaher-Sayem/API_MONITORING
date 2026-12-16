from pathlib import Path

from apimon.core.branding import PRODUCT_NAME
from apimon.core.config import Settings


def test_product_name_is_centralized():
    assert PRODUCT_NAME == "APIMon"


def test_sqlite_url_defaults_under_data_dir(tmp_path: Path):
    settings = Settings(data_dir=tmp_path / "state", secret_key=None)
    assert settings.sqlalchemy_url.startswith("sqlite+aiosqlite:///")
    assert settings.sqlalchemy_url.endswith("apimon.db")


def test_postgres_url_is_normalized(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/apimon")
    settings = Settings(database_url="postgresql://user:pass@localhost:5432/apimon")
    assert settings.sqlalchemy_url == "postgresql+asyncpg://user:pass@localhost:5432/apimon"


def test_explicit_database_url_wins(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path,
        database_url="sqlite+aiosqlite:////tmp/custom.db",
        secret_key=None,
    )
    assert settings.sqlalchemy_url == "sqlite+aiosqlite:////tmp/custom.db"


def test_env_prefix_overrides_port(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APIMON_PORT", "9911")
    settings = Settings(data_dir=tmp_path, _env_file=None)
    assert settings.port == 9911
