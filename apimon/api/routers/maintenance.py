from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.auth import add_audit
from apimon.core.errors import AppError, NotFoundError
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.core.time import ensure_utc, isoformat, utcnow
from apimon.db.enums import Role
from apimon.db.models import Endpoint, Group, MaintenanceWindow, Service
from apimon.incidents.maintenance import affected_endpoints, maintenance_active_at
from apimon.scanner.service import get_project_or_404

router = APIRouter(prefix="/api/v1", tags=["maintenance"])


class MaintenanceCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    starts_at: datetime
    ends_at: datetime
    recurrence: Literal["none", "daily", "weekly", "monthly"] = "none"
    timezone: str = "UTC"
    scope_type: Literal["project", "service", "group", "endpoint"] = "project"
    scope_id: UUID | None = None
    suppress_alerts: bool = True

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Unknown timezone") from exc
        return value


class MaintenanceUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    recurrence: Literal["none", "daily", "weekly", "monthly"] | None = None
    timezone: str | None = None
    scope_type: Literal["project", "service", "group", "endpoint"] | None = None
    scope_id: UUID | None = None
    suppress_alerts: bool | None = None

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return value
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Unknown timezone") from exc
        return value


async def _validate_scope(db: AsyncSession, project_id: UUID, scope_type: str, scope_id: UUID | None) -> UUID | None:
    if scope_type == "project":
        if scope_id is not None and scope_id != project_id:
            raise AppError("invalid_scope", "Project-scoped windows cannot target another project", status_code=422)
        return None
    if scope_id is None:
        raise AppError("invalid_scope", "scope_id is required for service, group, or endpoint windows", status_code=422)
    if scope_type == "service":
        service = await db.get(Service, scope_id)
        valid = service is not None and service.deleted_at is None and service.project_id == project_id
    elif scope_type == "group":
        group = await db.get(Group, scope_id)
        if group is None or group.deleted_at is not None:
            valid = False
        else:
            service = await db.get(Service, group.service_id)
            valid = service is not None and service.project_id == project_id
    else:
        endpoint = await db.get(Endpoint, scope_id)
        valid = endpoint is not None and endpoint.deleted_at is None and endpoint.project_id == project_id
    if not valid:
        raise AppError("invalid_scope", "Scope does not exist in this project", status_code=422)
    return scope_id


def _validate_times(starts_at: datetime, ends_at: datetime) -> tuple[datetime, datetime]:
    start = ensure_utc(starts_at)
    end = ensure_utc(ends_at)
    if start is None or end is None or end <= start:
        raise AppError("invalid_window", "Maintenance end time must be after the start time", status_code=422)
    return start, end


async def _load_window(db: AsyncSession, window_id: UUID) -> MaintenanceWindow:
    window = await db.get(MaintenanceWindow, window_id)
    if window is None:
        raise NotFoundError("Maintenance window", window_id)
    return window


async def _serialize_window(db: AsyncSession, window: MaintenanceWindow) -> dict:
    affected = await affected_endpoints(db, window)
    now = utcnow()
    return {
        "id": str(window.id),
        "project_id": str(window.project_id),
        "name": window.name,
        "starts_at": isoformat(window.starts_at),
        "ends_at": isoformat(window.ends_at),
        "recurrence": window.recurrence,
        "timezone": window.timezone,
        "scope_type": window.scope_type,
        "scope_id": str(window.scope_id) if window.scope_id else None,
        "suppress_alerts": window.suppress_alerts,
        "is_active": maintenance_active_at(window, now),
        "affected_count": len(affected),
        "affected_endpoints": [
            {
                "id": str(endpoint.id),
                "method": endpoint.method,
                "path": endpoint.path,
                "name": endpoint.name,
                "service_id": str(endpoint.service_id),
            }
            for endpoint in affected[:100]
        ],
        "created_at": isoformat(window.created_at),
    }


@router.get("/projects/{project_id}/maintenance")
async def list_windows(
    project_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    rows = (
        await db.execute(
            select(MaintenanceWindow)
            .where(MaintenanceWindow.project_id == project_id)
            .order_by(MaintenanceWindow.starts_at.desc())
        )
    ).scalars().all()
    return {"items": [await _serialize_window(db, row) for row in rows]}


@router.post("/projects/{project_id}/maintenance", status_code=201)
async def create_window(
    project_id: UUID,
    payload: MaintenanceCreateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    start, end = _validate_times(payload.starts_at, payload.ends_at)
    scope_id = await _validate_scope(db, project_id, payload.scope_type, payload.scope_id)
    window = MaintenanceWindow(
        project_id=project_id,
        name=payload.name.strip(),
        starts_at=start,
        ends_at=end,
        recurrence=payload.recurrence,
        timezone=payload.timezone,
        scope_type=payload.scope_type,
        scope_id=scope_id,
        suppress_alerts=payload.suppress_alerts,
    )
    db.add(window)
    await db.flush()
    add_audit(db, action="maintenance.created", user_id=ctx.user.id, entity_type="maintenance_window", entity_id=window.id, ip_address=request.client.host if request.client else None)
    await db.commit()
    return await _serialize_window(db, window)


@router.get("/maintenance/{window_id}")
async def get_window(
    window_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    window = await _load_window(db, window_id)
    return await _serialize_window(db, window)


@router.get("/maintenance/{window_id}/preview")
async def preview_window(
    window_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    window = await _load_window(db, window_id)
    endpoints = await affected_endpoints(db, window)
    return {
        "items": [
            {
                "id": str(e.id),
                "method": e.method,
                "path": e.path,
                "name": e.name,
                "service_id": str(e.service_id),
            }
            for e in endpoints
        ],
        "total": len(endpoints),
    }


@router.patch("/maintenance/{window_id}")
async def update_window(
    window_id: UUID,
    payload: MaintenanceUpdateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    window = await _load_window(db, window_id)
    data = payload.model_dump(exclude_unset=True)
    start = ensure_utc(data.get("starts_at")) if data.get("starts_at") is not None else ensure_utc(window.starts_at)
    end = ensure_utc(data.get("ends_at")) if data.get("ends_at") is not None else ensure_utc(window.ends_at)
    if start is None or end is None:
        raise AppError("invalid_window", "Maintenance window times are invalid", status_code=422)
    start, end = _validate_times(start, end)
    if "scope_type" in data or "scope_id" in data:
        scope_type = data.get("scope_type") or window.scope_type
        scope_id_raw = data.get("scope_id", window.scope_id)
        window.scope_id = await _validate_scope(db, window.project_id, scope_type, scope_id_raw)
        window.scope_type = scope_type
    if "name" in data and data["name"] is not None:
        window.name = data["name"].strip()
    window.starts_at = start
    window.ends_at = end
    for field in ("recurrence", "timezone", "suppress_alerts"):
        if field in data and data[field] is not None:
            setattr(window, field, data[field])
    add_audit(db, action="maintenance.updated", user_id=ctx.user.id, entity_type="maintenance_window", entity_id=window.id, ip_address=request.client.host if request.client else None)
    await db.commit()
    return await _serialize_window(db, window)


@router.delete("/maintenance/{window_id}", status_code=204)
async def delete_window(
    window_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    window = await _load_window(db, window_id)
    add_audit(db, action="maintenance.deleted", user_id=ctx.user.id, entity_type="maintenance_window", entity_id=window.id, ip_address=request.client.host if request.client else None)
    await db.delete(window)
    await db.commit()
    return Response(status_code=204)
