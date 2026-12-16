from __future__ import annotations

import json
from datetime import timedelta
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.auth import add_audit
from apimon.core.errors import AppError, ConflictError, NotFoundError
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.core.time import utcnow
from apimon.db.enums import Role
from apimon.db.models import Endpoint, EndpointConfig, Group, Service
from apimon.scanner.extractors_common import normalize_path, path_parameters
from apimon.scanner.persistence import create_endpoint_from_dict, serialize_endpoint
from apimon.scanner.service import get_project_or_404

router = APIRouter(prefix="/api/v1", tags=["endpoints"])

HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
SAFE_METHODS = {"GET", "HEAD"}


class EndpointCreateRequest(BaseModel):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"] = "GET"
    path: str = Field(min_length=1, max_length=1000)
    name: str | None = Field(default=None, max_length=240)
    description: str | None = None
    service_name: str | None = Field(default=None, max_length=160)
    group_name: str | None = Field(default=None, max_length=160)
    auth_required: bool | None = None

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith("/"):
            raise ValueError("Path must start with /")
        if any(ch.isspace() for ch in value):
            raise ValueError("Path must not contain whitespace")
        return normalize_path(value)


class EndpointUpdateRequest(BaseModel):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"] | None = None
    path: str | None = Field(default=None, min_length=1, max_length=1000)
    name: str | None = Field(default=None, max_length=240)
    description: str | None = None
    service_id: UUID | None = None
    group_id: UUID | None = None
    auth_required: bool | None = None
    url_override: str | None = Field(default=None, max_length=1000)
    headers: dict[str, str] | None = None
    query_params: dict[str, Any] | None = None
    body_template: str | None = None
    timeout_s: float | None = Field(default=None, ge=0.5, le=120)
    interval_s: int | None = Field(default=None, ge=5, le=86400)
    expected_status: list[int] | None = Field(default=None, min_length=1, max_length=30)
    assertions: list[dict[str, Any]] | None = Field(default=None, max_length=30)
    max_latency_ms: int | None = Field(default=None, ge=1, le=600000)
    follow_redirects: bool | None = None
    region_label: str | None = Field(default=None, max_length=60)
    is_paused: bool | None = None
    safety_acknowledged: bool | None = None

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value.startswith("/") or any(ch.isspace() for ch in value):
            raise ValueError("Path must start with / and contain no whitespace")
        return normalize_path(value)

    @field_validator("expected_status")
    @classmethod
    def _validate_statuses(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return value
        for code in value:
            if code < 100 or code > 599:
                raise ValueError("Expected status codes must be between 100 and 599")
        return sorted(set(value))


class BulkActionRequest(BaseModel):
    action: Literal["pause", "resume", "set_interval", "delete"]
    endpoint_ids: list[UUID] = Field(min_length=1, max_length=5000)
    interval_s: int | None = Field(default=None, ge=5, le=86400)
    safety_acknowledged: bool = False


async def _load_endpoint(db: AsyncSession, endpoint_id: UUID) -> tuple[Endpoint, EndpointConfig, str, str | None]:
    endpoint = (
        await db.execute(select(Endpoint).where(Endpoint.id == endpoint_id, Endpoint.deleted_at.is_(None)))
    ).scalar_one_or_none()
    if endpoint is None:
        raise NotFoundError("Endpoint", endpoint_id)
    config = (
        await db.execute(select(EndpointConfig).where(EndpointConfig.endpoint_id == endpoint.id))
    ).scalar_one_or_none()
    if config is None:
        config = EndpointConfig(
            endpoint_id=endpoint.id,
            is_paused=endpoint.method not in SAFE_METHODS,
            next_run_at=None if endpoint.method not in SAFE_METHODS else utcnow() + timedelta(seconds=5),
        )
        db.add(config)
        await db.flush()
    service = await db.get(Service, endpoint.service_id)
    group = await db.get(Group, endpoint.group_id) if endpoint.group_id else None
    return endpoint, config, service.name if service else "", group.name if group else None


def _schedule_unpause(config: EndpointConfig) -> None:
    now = utcnow()
    config.is_paused = False
    if config.next_run_at is None:
        config.next_run_at = now + timedelta(seconds=5)


@router.get("/projects/{project_id}/endpoints")
async def list_endpoints(
    project_id: UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
    search: str | None = Query(default=None, max_length=200),
    service_id: UUID | None = None,
    group_id: UUID | None = None,
    method: str | None = None,
    confidence: str | None = None,
    state_filter: str | None = Query(default=None, alias="status"),
    source: str | None = None,
    sort: str = Query(default="path"),
    order: Literal["asc", "desc"] = "asc",
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    base = (
        select(Endpoint, EndpointConfig, Service.name, Group.name)
        .join(EndpointConfig, EndpointConfig.endpoint_id == Endpoint.id, isouter=True)
        .join(Service, Service.id == Endpoint.service_id)
        .join(Group, Group.id == Endpoint.group_id, isouter=True)
        .where(Endpoint.project_id == project_id, Endpoint.deleted_at.is_(None))
    )
    if search:
        pattern = f"%{search.strip()}%"
        base = base.where(
            or_(
                Endpoint.path.ilike(pattern),
                Endpoint.name.ilike(pattern),
                Endpoint.description.ilike(pattern),
                Endpoint.method.ilike(pattern),
            )
        )
    if service_id:
        base = base.where(Endpoint.service_id == service_id)
    if group_id:
        base = base.where(Endpoint.group_id == group_id)
    if method:
        base = base.where(Endpoint.method == method.upper())
    if confidence:
        base = base.where(Endpoint.confidence == confidence)
    if state_filter == "paused":
        base = base.where(EndpointConfig.is_paused.is_(True))
    elif state_filter in {"active", "unpaused"}:
        base = base.where(EndpointConfig.is_paused.is_(False))
    # source filter is applied in later phases when real-traffic data is present.
    _ = source

    total = int((await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one())
    sort_columns = {
        "path": Endpoint.path,
        "method": Endpoint.method,
        "confidence": Endpoint.confidence,
        "created_at": Endpoint.created_at,
        "updated_at": Endpoint.updated_at,
        "last_run_at": EndpointConfig.last_run_at,
    }
    column = sort_columns.get(sort, Endpoint.path)
    base = base.order_by(column.desc() if order == "desc" else column.asc(), Endpoint.method.asc())
    rows = (await db.execute(base.limit(page_size).offset((page - 1) * page_size))).all()
    items = []
    for endpoint, config, service_name, group_name in rows:
        health = "paused" if (config is None or config.is_paused) else "unknown"
        items.append(
            serialize_endpoint(endpoint, config, service_name=service_name, group_name=group_name, health=health)
        )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("/projects/{project_id}/endpoints", status_code=201)
async def create_manual_endpoint(
    project_id: UUID,
    payload: EndpointCreateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await get_project_or_404(db, project_id)
    data = {
        "method": payload.method,
        "path": payload.path,
        "name": payload.name,
        "description": payload.description,
        "auth_required": payload.auth_required,
        "parameters": path_parameters(payload.path),
        "tags": [payload.group_name] if payload.group_name else [],
        "confidence": "high",
        "framework": "manual",
        "source_origin": "manual",
        "service_name": payload.service_name or project.name,
        "group_name": payload.group_name or "manual",
    }
    endpoint = await create_endpoint_from_dict(db, project, data, is_manual=True)
    config = (await db.execute(select(EndpointConfig).where(EndpointConfig.endpoint_id == endpoint.id))).scalar_one()
    service = await db.get(Service, endpoint.service_id)
    group = await db.get(Group, endpoint.group_id) if endpoint.group_id else None
    add_audit(
        db,
        action="endpoint.created",
        user_id=ctx.user.id,
        entity_type="endpoint",
        entity_id=endpoint.id,
        ip_address=request.client.host if request.client else None,
        details={"method": endpoint.method, "path": endpoint.path},
    )
    await db.commit()
    return serialize_endpoint(endpoint, config, service_name=service.name if service else "", group_name=group.name if group else None)


@router.get("/endpoints/{endpoint_id}")
async def get_endpoint(
    endpoint_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    endpoint, config, service_name, group_name = await _load_endpoint(db, endpoint_id)
    return serialize_endpoint(
        endpoint,
        config,
        service_name=service_name,
        group_name=group_name,
        health="paused" if config.is_paused else "unknown",
    )


@router.patch("/endpoints/{endpoint_id}")
async def update_endpoint(
    endpoint_id: UUID,
    payload: EndpointUpdateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    endpoint, config, _, _ = await _load_endpoint(db, endpoint_id)
    data = payload.model_dump(exclude_unset=True)
    new_method = (data.get("method") or endpoint.method).upper()
    new_path = data.get("path") or endpoint.path

    # Unpause safety check uses the proposed method and acknowledgement state.
    wants_unpause = data.get("is_paused") is False
    acknowledged = bool(data.get("safety_acknowledged")) or config.safety_acknowledged
    if wants_unpause and new_method not in SAFE_METHODS and not acknowledged:
        raise AppError(
            "safety_acknowledgement_required",
            "Write requests can have side effects. Set safety_acknowledged=true to enable active checks for this endpoint.",
            status_code=400,
        )
    if (
        new_method != endpoint.method
        and new_method not in SAFE_METHODS
        and not data.get("is_paused", True)
        and not data.get("safety_acknowledged")
    ):
        raise AppError(
            "safety_acknowledgement_required",
            "Changing to a write method requires explicit safety acknowledgement.",
            status_code=400,
        )

    if "path" in data or "method" in data:
        duplicate = (
            await db.execute(
                select(Endpoint).where(
                    Endpoint.project_id == endpoint.project_id,
                    Endpoint.service_id == endpoint.service_id,
                    Endpoint.method == new_method,
                    Endpoint.path == new_path,
                    Endpoint.id != endpoint.id,
                    Endpoint.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if duplicate is not None:
            raise ConflictError("endpoint_exists", "An endpoint with this method and path already exists in the service")
        endpoint.method = new_method
        endpoint.path = new_path
        endpoint.parameters = [p for p in endpoint.parameters if p.get("in") != "path"] + path_parameters(new_path)

    if "service_id" in data and data["service_id"] is not None:
        service = await db.get(Service, data["service_id"])
        if service is None or service.deleted_at is not None or service.project_id != endpoint.project_id:
            raise AppError("invalid_service", "Service does not belong to this project", status_code=422)
        endpoint.service_id = service.id
        endpoint.group_id = None
    if "group_id" in data:
        if data["group_id"] is None:
            endpoint.group_id = None
        else:
            group = await db.get(Group, data["group_id"])
            if group is None or group.deleted_at is not None:
                raise AppError("invalid_group", "Group not found", status_code=422)
            service = await db.get(Service, group.service_id)
            if service is None or service.project_id != endpoint.project_id:
                raise AppError("invalid_group", "Group does not belong to this project", status_code=422)
            endpoint.group_id = group.id
            endpoint.service_id = group.service_id
    for field in ("name", "description", "auth_required"):
        if field in data:
            setattr(endpoint, field, data[field])

    if "headers" in data:
        config.headers_encrypted = (
            request.app.state.secret_box.encrypt(json.dumps(data["headers"])) if data["headers"] is not None else None
        )
    for field in ("url_override", "body_template", "max_latency_ms"):
        if field in data:
            setattr(config, field, data[field])
    for field in ("query_params", "timeout_s", "interval_s", "expected_status", "assertions", "follow_redirects", "region_label"):
        if field in data and data[field] is not None:
            setattr(config, field, data[field])
    if "safety_acknowledged" in data and data["safety_acknowledged"] is not None:
        config.safety_acknowledged = bool(data["safety_acknowledged"])
    if "is_paused" in data and data["is_paused"] is not None:
        if data["is_paused"]:
            config.is_paused = True
            config.next_run_at = None
        else:
            _schedule_unpause(config)
    elif not config.is_paused:
        # Keep config consistent if the method became non-safe while acknowledged.
        config.safety_acknowledged = config.safety_acknowledged or bool(data.get("safety_acknowledged"))
    if "interval_s" in data and data["interval_s"] is not None and not config.is_paused and config.next_run_at is None:
        config.next_run_at = utcnow() + timedelta(seconds=5)
    endpoint.updated_at = utcnow()
    add_audit(
        db,
        action="endpoint.updated",
        user_id=ctx.user.id,
        entity_type="endpoint",
        entity_id=endpoint.id,
        ip_address=request.client.host if request.client else None,
        details={"fields": sorted(data.keys())},
    )
    await db.commit()
    endpoint, config, service_name, group_name = await _load_endpoint(db, endpoint_id)
    return serialize_endpoint(
        endpoint, config, service_name=service_name, group_name=group_name, health="paused" if config.is_paused else "unknown"
    )


@router.delete("/endpoints/{endpoint_id}", status_code=204)
async def delete_endpoint(
    endpoint_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> None:
    endpoint, config, _, _ = await _load_endpoint(db, endpoint_id)
    endpoint.deleted_at = utcnow()
    config.is_paused = True
    config.next_run_at = None
    add_audit(
        db,
        action="endpoint.deleted",
        user_id=ctx.user.id,
        entity_type="endpoint",
        entity_id=endpoint.id,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()


@router.post("/projects/{project_id}/endpoints/bulk")
async def bulk_endpoint_action(
    project_id: UUID,
    payload: BulkActionRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    rows = (
        await db.execute(
            select(Endpoint, EndpointConfig)
            .join(EndpointConfig, EndpointConfig.endpoint_id == Endpoint.id, isouter=True)
            .where(
                Endpoint.project_id == project_id,
                Endpoint.id.in_(payload.endpoint_ids),
                Endpoint.deleted_at.is_(None),
            )
        )
    ).all()
    if not rows:
        raise NotFoundError("Endpoint")
    configs: list[EndpointConfig] = []
    for endpoint, config in rows:
        if config is None:
            config = EndpointConfig(endpoint_id=endpoint.id, is_paused=endpoint.method not in SAFE_METHODS)
            db.add(config)
        configs.append(config)
    if payload.action == "resume":
        unsafe = [ep for ep, _ in rows if ep.method not in SAFE_METHODS]
        if unsafe and not payload.safety_acknowledged:
            raise AppError(
                "safety_acknowledgement_required",
                f"{len(unsafe)} write endpoint(s) require explicit safety acknowledgement before resuming.",
                status_code=400,
            )
        for endpoint, config in rows:
            if endpoint.method not in SAFE_METHODS:
                config.safety_acknowledged = True
            _schedule_unpause(config)
    elif payload.action == "pause":
        for config in configs:
            config.is_paused = True
            config.next_run_at = None
    elif payload.action == "set_interval":
        if payload.interval_s is None:
            raise AppError("missing_interval", "interval_s is required", status_code=422)
        for _endpoint, config in rows:
            config.interval_s = payload.interval_s
            if not config.is_paused and config.next_run_at is None:
                config.next_run_at = utcnow() + timedelta(seconds=5)
    elif payload.action == "delete":
        now = utcnow()
        for endpoint, config in rows:
            endpoint.deleted_at = now
            config.is_paused = True
            config.next_run_at = None
    add_audit(
        db,
        action=f"endpoint.bulk_{payload.action}",
        user_id=ctx.user.id,
        entity_type="project",
        entity_id=project_id,
        ip_address=request.client.host if request.client else None,
        details={"count": len(rows), "interval_s": payload.interval_s},
    )
    await db.commit()
    return {"updated": len(rows), "action": payload.action}
