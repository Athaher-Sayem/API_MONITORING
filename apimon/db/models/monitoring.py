from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from apimon.core.time import utcnow
from apimon.db.base import Base, CreatedAtMixin, UUIDMixin


class CheckResult(UUIDMixin, Base):
    __tablename__ = "check_results"
    __table_args__ = (
        Index("ix_check_results_endpoint_time", "endpoint_id", "checked_at"),
        Index("ix_check_results_endpoint_source_time", "endpoint_id", "source", "checked_at"),
    )

    endpoint_id: Mapped[UUID] = mapped_column(ForeignKey("endpoints.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    total_ms: Mapped[float] = mapped_column(Float, nullable=False)
    dns_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    connect_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    tls_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    ttfb_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    transfer_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    assertion_failures: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    response_headers: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, nullable=False)
    body_snippet: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_method: Mapped[str] = mapped_column(String(10), default="GET", nullable=False)
    request_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    client_app_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("sdk_clients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    ssl_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trace_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    in_maintenance: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class MetricRollup(UUIDMixin, Base):
    __tablename__ = "metric_rollups"
    __table_args__ = (
        UniqueConstraint("endpoint_id", "resolution", "bucket_start", "source", name="uq_metric_rollup_bucket"),
        Index("ix_metric_rollups_bucket", "resolution", "bucket_start"),
    )

    endpoint_id: Mapped[UUID] = mapped_column(ForeignKey("endpoints.id", ondelete="CASCADE"), index=True)
    resolution: Mapped[str] = mapped_column(String(8), nullable=False)
    bucket_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    success_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    min_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    p50_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    p90_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    p95_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    p99_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    max_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    status_2xx: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status_3xx: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status_4xx: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status_5xx: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    timeout_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    network_error_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    latency_histogram: Mapped[dict[str, int]] = mapped_column(JSON, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SdkClient(UUIDMixin, CreatedAtMixin, Base):
    __tablename__ = "sdk_clients"
    __table_args__ = (UniqueConstraint("project_id", "name", "language", name="uq_sdk_clients_project_name_lang"),)

    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    language: Mapped[str] = mapped_column(String(40), nullable=False)
    framework: Mapped[str | None] = mapped_column(String(60), nullable=True)
    sdk_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sampling_rate: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IngestBatchReceipt(UUIDMixin, CreatedAtMixin, Base):
    __tablename__ = "ingest_batch_receipts"

    batch_id: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    record_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="accepted", nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
