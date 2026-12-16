from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.errors import NotFoundError
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.core.time import ensure_utc, isoformat, utcnow
from apimon.db.enums import Role
from apimon.db.models import Endpoint, Incident, IncidentEndpoint, IncidentEvent, IncidentNote, User
from apimon.incidents.lifecycle import (
    acknowledge_incident,
    add_note,
    mute_incident,
    resolve_incident,
)
from apimon.scanner.service import get_project_or_404

router = APIRouter(prefix="/api/v1", tags=["incidents"])


class MuteRequest(BaseModel):
    minutes: int = Field(default=60, ge=1, le=10080)


class NoteRequest(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


async def _publish(request: Request, event: dict) -> None:
    runtime = getattr(request.app.state, "runtime", None)
    bus = getattr(runtime, "event_bus", None) if runtime is not None else None
    if bus is not None:
        await bus.publish(event)


async def _load_incident(db: AsyncSession, incident_id: UUID) -> Incident:
    incident = await db.get(Incident, incident_id)
    if incident is None:
        raise NotFoundError("Incident", incident_id)
    return incident


def _duration_seconds(incident: Incident, now) -> int:  # type: ignore[no-untyped-def]
    started = ensure_utc(incident.started_at)
    if started is None:
        return 0
    ended = ensure_utc(incident.ended_at) or now
    return max(0, int((ended - started).total_seconds()))


async def serialize_incident(db: AsyncSession, incident: Incident, *, detail: bool = False) -> dict:
    now = utcnow()
    rows = (
        await db.execute(
            select(IncidentEndpoint, Endpoint)
            .join(Endpoint, Endpoint.id == IncidentEndpoint.endpoint_id)
            .where(IncidentEndpoint.incident_id == incident.id)
        )
    ).all()
    endpoints = [
        {
            "endpoint_id": str(endpoint.id),
            "method": endpoint.method,
            "path": endpoint.path,
            "name": endpoint.name,
            "service_id": str(endpoint.service_id),
            "first_failure_at": isoformat(link.first_failure_at),
            "recovered_at": isoformat(link.recovered_at),
            "error_types": link.error_types or [],
        }
        for link, endpoint in rows
    ]
    child_count = 0
    if incident.is_group:
        child_count = int(
            (await db.execute(select(func.count()).select_from(Incident).where(Incident.parent_id == incident.id))).scalar_one()
        )
    muted_until = ensure_utc(incident.muted_until)
    payload: dict[str, Any] = {
        "id": str(incident.id),
        "project_id": str(incident.project_id),
        "service_id": str(incident.service_id) if incident.service_id else None,
        "parent_id": str(incident.parent_id) if incident.parent_id else None,
        "title": incident.title,
        "description": incident.description,
        "status": incident.status,
        "severity": incident.severity,
        "is_group": incident.is_group,
        "started_at": isoformat(incident.started_at),
        "ended_at": isoformat(incident.ended_at),
        "duration_seconds": _duration_seconds(incident, now),
        "acknowledged_at": isoformat(incident.acknowledged_at),
        "acknowledged_by": str(incident.acknowledged_by) if incident.acknowledged_by else None,
        "resolved_at": isoformat(incident.resolved_at),
        "resolved_by": str(incident.resolved_by) if incident.resolved_by else None,
        "muted_until": isoformat(incident.muted_until),
        "is_muted": bool(muted_until and muted_until > now),
        "endpoint_count": len(endpoints),
        "endpoints": endpoints,
        "child_count": child_count,
    }
    if detail:
        events = (
            await db.execute(
                select(IncidentEvent, User.name)
                .join(User, User.id == IncidentEvent.actor_user_id, isouter=True)
                .where(IncidentEvent.incident_id == incident.id)
                .order_by(IncidentEvent.at.asc())
            )
        ).all()
        notes = (
            await db.execute(
                select(IncidentNote, User.name)
                .join(User, User.id == IncidentNote.user_id, isouter=True)
                .where(IncidentNote.incident_id == incident.id)
                .order_by(IncidentNote.created_at.asc())
            )
        ).all()
        payload["events"] = [
            {
                "id": str(event.id),
                "at": isoformat(event.at),
                "event_type": event.event_type,
                "message": event.message,
                "actor_user_id": str(event.actor_user_id) if event.actor_user_id else None,
                "actor_name": actor_name,
                "data": event.data or {},
            }
            for event, actor_name in events
        ]
        payload["notes"] = [
            {
                "id": str(note.id),
                "body": note.body,
                "user_id": str(note.user_id) if note.user_id else None,
                "author_name": author_name or "System",
                "created_at": isoformat(note.created_at),
            }
            for note, author_name in notes
        ]
        payload["window"] = {
            "start": isoformat(incident.started_at),
            "end": isoformat(incident.ended_at) or isoformat(now),
        }
    return payload


@router.get("/projects/{project_id}/incidents")
async def list_incidents(
    project_id: UUID,
    status: str = Query(default="all", pattern="^(all|open|ongoing|acknowledged|resolved)$"),
    severity: str | None = Query(default=None, pattern="^(info|warning|critical)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    conditions = [Incident.project_id == project_id]
    if status == "open":
        conditions.append(Incident.status != "resolved")
    elif status != "all":
        conditions.append(Incident.status == status)
    if severity:
        conditions.append(Incident.severity == severity)
    total = int((await db.execute(select(func.count()).select_from(Incident).where(*conditions))).scalar_one())
    rows = (
        await db.execute(
            select(Incident)
            .where(*conditions)
            .order_by(Incident.started_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()
    items = [await serialize_incident(db, row) for row in rows]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/projects/{project_id}/incidents/summary")
async def incident_summary(
    project_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    now = utcnow()
    rows = list((await db.execute(select(Incident).where(Incident.project_id == project_id))).scalars().all())
    resolved = [i for i in rows if i.status == "resolved"]
    durations = []
    for incident in resolved:
        started = ensure_utc(incident.started_at)
        ended = ensure_utc(incident.ended_at) or ensure_utc(incident.resolved_at)
        if started is not None and ended is not None and ended >= started:
            durations.append((ended - started).total_seconds() / 60.0)
    last_30 = [i for i in rows if (ensure_utc(i.started_at) or now) >= now - timedelta(days=30)]
    return {
        "total": len(rows),
        "ongoing": sum(1 for i in rows if i.status == "ongoing"),
        "acknowledged": sum(1 for i in rows if i.status == "acknowledged"),
        "resolved": len(resolved),
        "mttr_minutes": round(sum(durations) / len(durations), 2) if durations else 0.0,
        "incident_frequency_per_day": round(len(last_30) / 30.0, 3),
    }


@router.get("/incidents/{incident_id}")
async def get_incident(
    incident_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    incident = await _load_incident(db, incident_id)
    return await serialize_incident(db, incident, detail=True)


@router.post("/incidents/{incident_id}/acknowledge")
async def acknowledge(
    incident_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    incident = await _load_incident(db, incident_id)
    await acknowledge_incident(db, incident, ctx.user)
    await db.commit()
    await _publish(request, {"type": "incident.updated", "incident_id": str(incident.id), "project_id": str(incident.project_id), "status": incident.status})
    return await serialize_incident(db, incident, detail=True)


@router.post("/incidents/{incident_id}/resolve")
async def resolve(
    incident_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    incident = await _load_incident(db, incident_id)
    await resolve_incident(db, incident, ctx.user)
    await db.commit()
    await _publish(request, {"type": "incident.updated", "incident_id": str(incident.id), "project_id": str(incident.project_id), "status": incident.status})
    return await serialize_incident(db, incident, detail=True)


@router.post("/incidents/{incident_id}/mute")
async def mute(
    incident_id: UUID,
    payload: MuteRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    incident = await _load_incident(db, incident_id)
    await mute_incident(db, incident, ctx.user, payload.minutes)
    await db.commit()
    await _publish(request, {"type": "incident.updated", "incident_id": str(incident.id), "project_id": str(incident.project_id), "status": incident.status})
    return await serialize_incident(db, incident, detail=True)


@router.post("/incidents/{incident_id}/notes", status_code=201)
async def create_note(
    incident_id: UUID,
    payload: NoteRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    incident = await _load_incident(db, incident_id)
    await add_note(db, incident, ctx.user, payload.body)
    await db.commit()
    await _publish(request, {"type": "incident.updated", "incident_id": str(incident.id), "project_id": str(incident.project_id), "status": incident.status})
    return await serialize_incident(db, incident, detail=True)
