from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.auth import add_audit
from apimon.core.errors import AppError, NotFoundError
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.core.time import ensure_utc, isoformat, utcnow
from apimon.db.enums import Role
from apimon.db.models import (
    Endpoint,
    EndpointConfig,
    Incident,
    IncidentEndpoint,
    MetricRollup,
    Project,
    Service,
)
from apimon.db.repositories import SettingRepository
from apimon.scanner.service import get_project_or_404

router = APIRouter(prefix="/api/v1", tags=["status-page"])


class StatusPageSettingsRequest(BaseModel):
    enabled: bool


def _key(project_id: UUID) -> str:
    return f"status_page:{project_id}"


@router.get("/projects/{project_id}/status-page")
async def get_status_page_settings(
    project_id: UUID,
    request: Request,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    stored = await SettingRepository(db).get(_key(project_id), {"enabled": False})
    enabled = bool((stored or {}).get("enabled", False)) if isinstance(stored, dict) else False
    return {
        "enabled": enabled,
        "public_url": f"{request.app.state.settings.base_url.rstrip('/')}/status/{project_id}",
    }


@router.put("/projects/{project_id}/status-page")
async def update_status_page_settings(
    project_id: UUID,
    payload: StatusPageSettingsRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    await SettingRepository(db).set(_key(project_id), {"enabled": payload.enabled})
    add_audit(db, action="status_page.updated", user_id=ctx.user.id, entity_type="project", entity_id=project_id, ip_address=request.client.host if request.client else None, details={"enabled": payload.enabled})
    await db.commit()
    return {
        "enabled": payload.enabled,
        "public_url": f"{request.app.state.settings.base_url.rstrip('/')}/status/{project_id}",
    }


def _day_status(uptime: float | None) -> str:
    if uptime is None:
        return "no_data"
    if uptime >= 99.5:
        return "operational"
    if uptime >= 95.0:
        return "degraded"
    return "outage"


@router.get("/public/status/{project_id}")
async def public_status(project_id: UUID, request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    project = (
        await db.execute(select(Project).where(Project.id == project_id, Project.deleted_at.is_(None)))
    ).scalar_one_or_none()
    if project is None:
        raise NotFoundError("Status page", project_id)
    stored = await SettingRepository(db).get(_key(project_id), {"enabled": False})
    if not isinstance(stored, dict) or not stored.get("enabled"):
        raise AppError("status_page_disabled", "This status page is not enabled", status_code=404)

    now = utcnow()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days = [(today - timedelta(days=offset)).date() for offset in range(89, -1, -1)]
    since = today - timedelta(days=89)

    rows = (
        await db.execute(
            select(Endpoint, EndpointConfig, Service)
            .join(Service, Service.id == Endpoint.service_id)
            .join(EndpointConfig, EndpointConfig.endpoint_id == Endpoint.id, isouter=True)
            .where(Endpoint.project_id == project_id, Endpoint.deleted_at.is_(None))
            .order_by(Service.name.asc(), Endpoint.path.asc())
        )
    ).all()
    endpoints_by_service: dict[UUID, list[tuple[Endpoint, EndpointConfig | None]]] = {}
    service_names: dict[UUID, str] = {}
    for endpoint, config, service in rows:
        endpoints_by_service.setdefault(service.id, []).append((endpoint, config))
        service_names[service.id] = service.name

    rollups = (
        await db.execute(
            select(MetricRollup, Endpoint.service_id)
            .join(Endpoint, Endpoint.id == MetricRollup.endpoint_id)
            .where(
                Endpoint.project_id == project_id,
                Endpoint.deleted_at.is_(None),
                MetricRollup.resolution == "1d",
                MetricRollup.bucket_start >= since,
                MetricRollup.source == "active",
            )
        )
    ).all()
    per_service_day: dict[tuple[UUID, str], list[int]] = {}
    for rollup, service_id in rollups:
        day_key = (ensure_utc(rollup.bucket_start) or now).date().isoformat()
        bucket = per_service_day.setdefault((service_id, day_key), [0, 0])
        bucket[0] += int(rollup.count or 0)
        bucket[1] += int(rollup.success_count or 0)

    services_payload = []
    any_outage = False
    any_degraded = False
    for service_id, service_endpoints in endpoints_by_service.items():
        day_entries: list[dict[str, Any]] = []
        total_count = total_success = 0
        for day_value in days:
            day_iso = day_value.isoformat()
            counts = per_service_day.get((service_id, day_iso))
            if not counts or counts[0] == 0:
                day_entries.append({"date": day_iso, "uptime_percent": None, "status": "no_data"})
                continue
            count, success = counts
            total_count += count
            total_success += success
            uptime = round(success / count * 100.0, 4)
            day_entries.append({"date": day_iso, "uptime_percent": uptime, "status": _day_status(uptime)})
        states = []
        for endpoint, endpoint_config in service_endpoints:
            paused = endpoint_config.is_paused if endpoint_config is not None else endpoint.method not in {"GET", "HEAD"}
            if not paused:
                states.append(endpoint.health_state or "unknown")
        if any(state == "down" for state in states):
            current_status = "outage"
            any_outage = True
        elif any(state == "degraded" for state in states):
            current_status = "degraded"
            any_degraded = True
        else:
            current_status = "operational"
        services_payload.append(
            {
                "id": str(service_id),
                "name": service_names[service_id],
                "status": current_status,
                "uptime_percent": round(total_success / total_count * 100.0, 4) if total_count else None,
                "endpoint_count": len(service_endpoints),
                "days": day_entries,
            }
        )

    incidents = list(
        (
            await db.execute(
                select(Incident)
                .where(Incident.project_id == project_id, Incident.is_group.is_(False))
                .order_by(Incident.started_at.desc())
                .limit(10)
            )
        ).scalars().all()
    )
    incident_payload = []
    for incident in incidents:
        links = (
            await db.execute(
                select(Endpoint.method, Endpoint.path)
                .join(IncidentEndpoint, IncidentEndpoint.endpoint_id == Endpoint.id)
                .where(IncidentEndpoint.incident_id == incident.id)
            )
        ).all()
        started = ensure_utc(incident.started_at)
        ended = ensure_utc(incident.ended_at) or now
        incident_payload.append(
            {
                "id": str(incident.id),
                "title": incident.title,
                "status": incident.status,
                "severity": incident.severity,
                "started_at": isoformat(incident.started_at),
                "ended_at": isoformat(incident.ended_at),
                "duration_seconds": max(0, int((ended - started).total_seconds())) if started else 0,
                "affected_endpoints": [f"{method} {path}" for method, path in links],
            }
        )

    open_critical = any(i["status"] != "resolved" and i["severity"] == "critical" for i in incident_payload)
    if any_outage or open_critical:
        overall = "major_outage"
    elif any_degraded or any(i["status"] != "resolved" for i in incident_payload):
        overall = "partial_degradation"
    else:
        overall = "operational"

    branding_payload = {}
    try:
        from apimon.main import get_public_branding

        branding_payload = await get_public_branding(request)
    except Exception:
        branding_payload = {"product_name": "APIMon", "accent": "#6366F1", "accent_2": "#8B5CF6", "powered_by": True}
    return {
        "project": {"id": str(project.id), "name": project.name},
        "overall_status": overall,
        "services": services_payload,
        "incidents": incident_payload,
        "generated_at": isoformat(now),
        "branding": branding_payload,
    }
