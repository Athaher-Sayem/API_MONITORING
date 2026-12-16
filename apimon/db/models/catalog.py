from __future__ import annotations

from datetime import datetime
from typing import Any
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

from apimon.db.base import Base, CreatedAtMixin, SoftDeleteMixin, TimestampMixin, UUIDMixin


class Project(UUIDMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "projects"

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    repo_url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    repo_provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    default_branch: Mapped[str | None] = mapped_column(String(160), nullable=True)
    base_url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    auth_type: Mapped[str] = mapped_column(String(20), default="none", nullable=False)
    auth_config_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    github_token_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    webhook_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Service(UUIDMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "services"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_services_project_name"),)

    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class Group(UUIDMixin, CreatedAtMixin, SoftDeleteMixin, Base):
    __tablename__ = "groups"
    __table_args__ = (UniqueConstraint("service_id", "name", name="uq_groups_service_name"),)

    service_id: Mapped[UUID] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)


class Endpoint(UUIDMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "endpoints"
    __table_args__ = (
        Index("ix_endpoints_project_method_path", "project_id", "method", "path"),
        UniqueConstraint("project_id", "service_id", "method", "path", name="uq_endpoints_catalog_key"),
    )

    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    service_id: Mapped[UUID] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"), index=True)
    group_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("groups.id", ondelete="SET NULL"), nullable=True, index=True
    )
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    path: Mapped[str] = mapped_column(String(1000), nullable=False)
    name: Mapped[str | None] = mapped_column(String(240), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    auth_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    source_file: Mapped[str | None] = mapped_column(String(600), nullable=True)
    source_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    framework: Mapped[str | None] = mapped_column(String(80), nullable=True)
    confidence: Mapped[str] = mapped_column(String(10), default="medium", nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    parameters: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    related_tables: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    source_origin: Mapped[str] = mapped_column(String(20), default="code", nullable=False)
    is_manual: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    health_state: Mapped[str] = mapped_column(String(20), default="unknown", nullable=False)
    last_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    consecutive_successes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class EndpointConfig(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "endpoint_configs"

    endpoint_id: Mapped[UUID] = mapped_column(
        ForeignKey("endpoints.id", ondelete="CASCADE"), unique=True, index=True
    )
    url_override: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    headers_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    query_params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    body_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    timeout_s: Mapped[float] = mapped_column(Float, default=10.0, nullable=False)
    interval_s: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    expected_status: Mapped[list[int]] = mapped_column(JSON, default=lambda: [200], nullable=False)
    assertions: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    max_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    follow_redirects: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    region_label: Mapped[str] = mapped_column(String(60), default="default", nullable=False)
    is_paused: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    safety_acknowledged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SavedView(UUIDMixin, CreatedAtMixin, Base):
    __tablename__ = "saved_views"
    __table_args__ = (UniqueConstraint("project_id", "page", "name", name="uq_saved_views_project_page_name"),)

    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    page: Mapped[str] = mapped_column(String(40), default="endpoints", nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
