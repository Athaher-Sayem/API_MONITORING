from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from apimon.core.time import utcnow
from apimon.db.base import Base, UUIDMixin


class DiscoveryRun(UUIDMixin, Base):
    __tablename__ = "discovery_runs"
    __table_args__ = (Index("ix_discovery_runs_project_created", "project_id", "created_at"),)

    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    start_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    mode: Mapped[str] = mapped_column(String(20), default="auto", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    discovered_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    applied_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DiscoveryCandidate(UUIDMixin, Base):
    __tablename__ = "discovery_candidates"
    __table_args__ = (Index("ix_discovery_candidates_run_change", "run_id", "change_type"),)

    run_id: Mapped[UUID] = mapped_column(ForeignKey("discovery_runs.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    path: Mapped[str] = mapped_column(String(1000), nullable=False)
    name: Mapped[str | None] = mapped_column(String(240), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    auth_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    confidence: Mapped[str] = mapped_column(String(10), default="medium", nullable=False)
    source_origin: Mapped[str] = mapped_column(String(40), default="url_discovery", nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    parameters: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    baseline: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    change_type: Mapped[str] = mapped_column(String(20), default="added", nullable=False)
    existing_endpoint_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("endpoints.id", ondelete="SET NULL"), nullable=True, index=True
    )
    approval_status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
