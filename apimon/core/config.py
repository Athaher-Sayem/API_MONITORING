from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings. Environment variables use the APIMON_ prefix."""

    model_config = SettingsConfigDict(
        env_prefix="APIMON_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Path("./data")
    database_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("APIMON_DATABASE_URL", "DATABASE_URL", "database_url"),
    )
    secret_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("APIMON_SECRET_KEY", "secret_key"),
    )
    license_public_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("APIMON_LICENSE_PUBLIC_KEY", "license_public_key"),
    )
    host: str = "127.0.0.1"
    port: int = 8000
    base_url: str = "http://127.0.0.1:8000"
    environment: str = "production"
    log_level: str = "INFO"
    session_cookie: str = "apimon_session"
    session_ttl_hours: int = 168
    enable_background: bool = True
    demo_mode: bool = False
    test_mode: bool = False
    trial_days: int = 14
    cors_origins: list[str] = Field(default_factory=list)
    ssrf_allowlist: list[str] = Field(default_factory=list)
    llm_enabled_default: bool = False
    max_ingest_body_bytes: int = 5_000_000
    ingest_rate_limit_per_minute: int = 120_000
    version: str = "1.0.0"

    @property
    def sqlalchemy_url(self) -> str:
        if self.database_url:
            url = self.database_url
            if url.startswith("postgres://"):
                return "postgresql+asyncpg://" + url[len("postgres://") :]
            if url.startswith("postgresql://"):
                return "postgresql+asyncpg://" + url[len("postgresql://") :]
            return url
        data_dir = self.data_dir.resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite+aiosqlite:///{(data_dir / 'apimon.db').as_posix()}"

    @property
    def is_sqlite(self) -> bool:
        return self.sqlalchemy_url.startswith("sqlite")

    def ensure_dirs(self) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self.data_dir


@lru_cache
def get_settings() -> Settings:
    return Settings()


def clear_settings_cache() -> None:
    get_settings.cache_clear()
