from __future__ import annotations

import calendar
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.time import ensure_utc
from apimon.db.models import Endpoint, MaintenanceWindow


def _add_months(value: datetime, months: int) -> datetime:
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def maintenance_active_at(window: MaintenanceWindow, at: datetime) -> bool:
    starts_at = ensure_utc(window.starts_at)
    ends_at = ensure_utc(window.ends_at)
    at = ensure_utc(at) or at
    if starts_at is None or ends_at is None or at is None:
        return False
    duration = ends_at - starts_at
    if duration.total_seconds() <= 0:
        return starts_at <= at <= ends_at
    recurrence = (window.recurrence or "none").lower()
    if at < starts_at:
        return False
    if recurrence == "none":
        return starts_at <= at <= ends_at
    candidates: list[datetime] = []
    if recurrence in {"daily", "weekly"}:
        step_days = 1 if recurrence == "daily" else 7
        elapsed_days = (at - starts_at).total_seconds() / 86400.0
        k_max = int(elapsed_days // step_days) + 1
        for k in range(max(0, k_max - 2), k_max + 1):
            candidates.append(starts_at + timedelta(days=step_days * k))
    elif recurrence == "monthly":
        months_between = (at.year - starts_at.year) * 12 + (at.month - starts_at.month)
        for k in range(max(0, months_between - 1), months_between + 2):
            candidates.append(_add_months(starts_at, k))
    else:
        return starts_at <= at <= ends_at
    for candidate in candidates:
        if candidate >= starts_at and candidate <= at <= candidate + duration:
            return True
    return False


def endpoint_in_scope(window: MaintenanceWindow, endpoint: Endpoint) -> bool:
    scope_type = (window.scope_type or "project").lower()
    if scope_type == "project":
        return window.scope_id is None or window.scope_id == endpoint.project_id
    if window.scope_id is None:
        return False
    if scope_type == "service":
        return window.scope_id == endpoint.service_id
    if scope_type == "group":
        return endpoint.group_id is not None and window.scope_id == endpoint.group_id
    if scope_type == "endpoint":
        return window.scope_id == endpoint.id
    return False


async def active_windows_for_project(session: AsyncSession, project_id: UUID, at: datetime) -> list[MaintenanceWindow]:
    rows = (
        await session.execute(select(MaintenanceWindow).where(MaintenanceWindow.project_id == project_id))
    ).scalars().all()
    return [w for w in rows if maintenance_active_at(w, at)]


async def endpoint_maintenance_state(
    session: AsyncSession, project_id: UUID, endpoint: Endpoint, at: datetime
) -> tuple[bool, bool]:
    """Return (in_maintenance, alerts_suppressed) for an endpoint at a point in time."""
    in_maintenance = False
    suppressed = False
    for window in await active_windows_for_project(session, project_id, at):
        if endpoint_in_scope(window, endpoint):
            in_maintenance = True
            if window.suppress_alerts:
                suppressed = True
    return in_maintenance, suppressed


async def affected_endpoints(session: AsyncSession, window: MaintenanceWindow) -> list[Endpoint]:
    rows = (
        await session.execute(
            select(Endpoint).where(
                Endpoint.project_id == window.project_id, Endpoint.deleted_at.is_(None)
            )
        )
    ).scalars().all()
    return [endpoint for endpoint in rows if endpoint_in_scope(window, endpoint)]
