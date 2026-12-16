from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.errors import AppError
from apimon.core.time import ensure_utc, utcnow
from apimon.db.models import Incident, IncidentEndpoint, IncidentEvent, IncidentNote, User


def add_manual_event(
    session: AsyncSession,
    incident_id: UUID,
    event_type: str,
    message: str,
    *,
    actor_user_id: UUID | None = None,
    at: datetime | None = None,
    data: dict | None = None,
) -> None:
    session.add(
        IncidentEvent(
            incident_id=incident_id,
            at=ensure_utc(at) or utcnow(),
            event_type=event_type,
            message=message,
            actor_user_id=actor_user_id,
            data=data or {},
        )
    )


async def acknowledge_incident(session: AsyncSession, incident: Incident, user: User, now: datetime | None = None) -> Incident:
    now = ensure_utc(now) or utcnow()
    if incident.status == "resolved":
        raise AppError("incident_resolved", "Resolved incidents cannot be acknowledged", status_code=409)
    if incident.status == "acknowledged":
        return incident
    incident.status = "acknowledged"
    incident.acknowledged_at = now
    incident.acknowledged_by = user.id
    add_manual_event(
        session,
        incident.id,
        "acknowledged",
        f"{user.name} acknowledged the incident.",
        actor_user_id=user.id,
        at=now,
    )
    await session.flush()
    return incident


async def _resolve_single(session: AsyncSession, incident: Incident, user: User, now: datetime) -> None:
    incident.status = "resolved"
    incident.ended_at = now
    incident.resolved_at = now
    incident.resolved_by = user.id
    links = list(
        (await session.execute(select(IncidentEndpoint).where(IncidentEndpoint.incident_id == incident.id))).scalars().all()
    )
    for link in links:
        if link.recovered_at is None:
            link.recovered_at = now
    add_manual_event(
        session,
        incident.id,
        "resolved",
        f"{user.name} resolved the incident.",
        actor_user_id=user.id,
        at=now,
    )


async def resolve_incident(session: AsyncSession, incident: Incident, user: User, now: datetime | None = None) -> Incident:
    now = ensure_utc(now) or utcnow()
    if incident.status == "resolved":
        return incident
    if incident.is_group:
        children = list(
            (await session.execute(select(Incident).where(Incident.parent_id == incident.id))).scalars().all()
        )
        for child in children:
            if child.status != "resolved":
                await _resolve_single(session, child, user, now)
                add_manual_event(
                    session,
                    child.id,
                    "parent_resolved",
                    f"{user.name} resolved the parent service incident.",
                    actor_user_id=user.id,
                    at=now,
                )
    await _resolve_single(session, incident, user, now)
    await session.flush()
    if incident.parent_id is not None:
        parent = await session.get(Incident, incident.parent_id)
        if parent is not None and parent.status != "resolved":
            siblings = list(
                (await session.execute(select(Incident).where(Incident.parent_id == parent.id))).scalars().all()
            )
            if all(s.status == "resolved" for s in siblings):
                parent.status = "resolved"
                parent.ended_at = now
                parent.resolved_at = now
                add_manual_event(
                    session,
                    parent.id,
                    "resolved",
                    "All grouped endpoints were resolved.",
                    at=now,
                )
    return incident


async def mute_incident(
    session: AsyncSession, incident: Incident, user: User, minutes: int, now: datetime | None = None
) -> Incident:
    now = ensure_utc(now) or utcnow()
    if incident.status == "resolved":
        raise AppError("incident_resolved", "Resolved incidents cannot be muted", status_code=409)
    if not 1 <= minutes <= 10080:
        raise AppError("invalid_mute_duration", "Mute duration must be between 1 and 10080 minutes", status_code=422)
    incident.muted_until = now + timedelta(minutes=minutes)
    add_manual_event(
        session,
        incident.id,
        "muted",
        f"{user.name} muted alerts for {minutes} minutes.",
        actor_user_id=user.id,
        at=now,
        data={"muted_until": incident.muted_until.isoformat()},
    )
    await session.flush()
    return incident


async def add_note(session: AsyncSession, incident: Incident, user: User, body: str, now: datetime | None = None) -> IncidentNote:
    now = ensure_utc(now) or utcnow()
    text = body.strip()
    if not text:
        raise AppError("empty_note", "Note cannot be empty", status_code=422)
    if len(text) > 5000:
        raise AppError("note_too_long", "Note cannot exceed 5000 characters", status_code=422)
    note = IncidentNote(incident_id=incident.id, user_id=user.id, body=text, created_at=now)
    session.add(note)
    add_manual_event(
        session,
        incident.id,
        "note",
        f"{user.name} added a note.",
        actor_user_id=user.id,
        at=now,
    )
    await session.flush()
    return note
