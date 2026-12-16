from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class SdkClientInfo(BaseModel):
    app_name: str = Field(default="unnamed-app", min_length=1, max_length=160)
    language: str = Field(default="unknown", min_length=1, max_length=40)
    framework: str | None = Field(default=None, max_length=60)
    sdk_version: str | None = Field(default=None, max_length=40)
    sampling_rate: float = Field(default=1.0, ge=0.0, le=1.0)


class SdkRecord(BaseModel):
    timestamp: datetime | None = None
    method: str = Field(default="GET", max_length=10)
    route: str = Field(min_length=1, max_length=500)
    status_code: int = Field(default=200, ge=100, le=599)
    duration_ms: float = Field(default=0.0, ge=0.0, le=3_600_000.0)
    request_size: int = Field(default=0, ge=0, le=1_000_000_000)
    response_size: int = Field(default=0, ge=0, le=1_000_000_000)
    error_class: str | None = Field(default=None, max_length=120)
    error_message: str | None = Field(default=None, max_length=1000)
    trace_id: str | None = Field(default=None, max_length=80)

    @field_validator("method")
    @classmethod
    def _normalize_method(cls, value: str) -> str:
        method = value.strip().upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}:
            raise ValueError("Unsupported HTTP method")
        return method

    @field_validator("route")
    @classmethod
    def _validate_route(cls, value: str) -> str:
        text = value.strip()
        if not text or any(ch.isspace() for ch in text):
            raise ValueError("Route must be a non-empty pattern without whitespace")
        if text.startswith(("http://", "https://")):
            # SDKs send route patterns, but strip an accidental origin defensively.
            from urllib.parse import urlsplit

            text = urlsplit(text).path or "/"
        if "?" in text or "#" in text:
            raise ValueError("Route must not contain query strings or fragments; send the route pattern")
        return text


class BatchPayload(BaseModel):
    batch_id: str = Field(min_length=8, max_length=120)
    client: SdkClientInfo = Field(default_factory=SdkClientInfo)
    records: list[SdkRecord] = Field(default_factory=list, max_length=5000)
