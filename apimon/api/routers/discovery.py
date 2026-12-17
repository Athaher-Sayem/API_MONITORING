from __future__ import annotations

import asyncio
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.auth import add_audit
from apimon.core.errors import AppError, ConflictError
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.db.enums import Role
from apimon.db.models import DiscoveryRun
from apimon.discovery.scope import get_scope, save_scope
from apimon.discovery.service import (
    apply_discovery_candidates,
    cancel_discovery_run,
    create_discovery_run,
    execute_discovery_run,
    get_run_or_404,
    load_candidates,
    reject_discovery_candidates,
    serialize_candidate,
    serialize_run,
    verification_payload,
    verify_domain,
)
from apimon.scanner.service import get_project_or_404

router = APIRouter(prefix="/api/v1", tags=["discovery"])


class UrlDiscoveryRequest(BaseModel):
    url: str = Field(min_length=3, max_length=1000)
    mode: Literal["auto", "static", "browser"] = "auto"
    probe: bool = True
    max_pages: int = Field(default=8, ge=1, le=25)
    max_scripts: int = Field(default=20, ge=1, le=60)
    max_probes: int = Field(default=30, ge=0, le=100)
    max_requests: int = Field(default=160, ge=10, le=600)
    max_browser_pages: int = Field(default=5, ge=1, le=15)


class DiscoverySettingsRequest(BaseModel):
    allow_subdomains: bool | None = None
    schedule_enabled: bool | None = None
    interval_hours: int | None = Field(default=None, ge=1, le=168)


class ApplyDiscoveryRequest(BaseModel):
    candidate_ids: list[UUID] | None = None
    activate: bool = True
    activate_unsafe: bool = False


class RejectDiscoveryRequest(BaseModel):
    candidate_ids: list[UUID] | None = None


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _submit(request: Request, run: DiscoveryRun) -> None:
    runner = getattr(request.app.state, "discovery_runner", None)
    if runner is not None:
        runner.submit(run.id)
        return
    task = asyncio.create_task(
        execute_discovery_run(
            run.id,
            request.app.state.session_factory,
            request.app.state.settings,
            getattr(request.app.state, "secret_box", None),
            None,
        )
    )
    request.app.state._discovery_fallback_tasks = getattr(request.app.state, "_discovery_fallback_tasks", set())
    request.app.state._discovery_fallback_tasks.add(task)
    task.add_done_callback(request.app.state._discovery_fallback_tasks.discard)


async def _publish(request: Request, event: dict[str, Any]) -> None:
    runtime = getattr(request.app.state, "runtime", None)
    bus = getattr(runtime, "event_bus", None) if runtime is not None else None
    if bus is not None:
        try:
            await bus.publish(event)
        except Exception:
            pass


@router.post("/projects/{project_id}/discovery/url", status_code=202)
async def start_url_discovery(
    project_id: UUID,
    payload: UrlDiscoveryRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await get_project_or_404(db, project_id)
    settings = request.app.state.settings
    run = await create_discovery_run(
        db,
        project,
        settings,
        payload.url,
        mode=payload.mode,
        probe=payload.probe,
        max_pages=payload.max_pages,
        max_scripts=payload.max_scripts,
        max_probes=payload.max_probes,
        max_requests=payload.max_requests,
        max_browser_pages=payload.max_browser_pages,
        audit_user_id=ctx.user.id,
        ip_address=_ip(request),
    )
    scope = await get_scope(db, project, settings)
    _submit(request, run)
    return serialize_run(run, scope=scope)


@router.get("/projects/{project_id}/discovery/runs")
async def list_project_discovery_runs(
    project_id: UUID,
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await get_project_or_404(db, project_id)
    settings = request.app.state.settings
    total = int(
        (
            await db.execute(
                select(func.count()).select_from(DiscoveryRun).where(DiscoveryRun.project_id == project_id)
            )
        ).scalar_one()
    )
    rows = (
        await db.execute(
            select(DiscoveryRun)
            .where(DiscoveryRun.project_id == project_id)
            .order_by(DiscoveryRun.created_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()
    scope = await get_scope(db, project, settings)
    return {
        "items": [serialize_run(run, scope=scope) for run in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/projects/{project_id}/discovery/settings")
async def get_discovery_settings(
    project_id: UUID,
    request: Request,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await get_project_or_404(db, project_id)
    settings = request.app.state.settings
    scope = await get_scope(db, project, settings)
    await db.commit()
    return verification_payload(project, scope, settings)


@router.put("/projects/{project_id}/discovery/settings")
async def update_discovery_settings(
    project_id: UUID,
    payload: DiscoverySettingsRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await get_project_or_404(db, project_id)
    settings = request.app.state.settings
    scope = await get_scope(db, project, settings)
    if payload.allow_subdomains is not None:
        scope.allow_subdomains = payload.allow_subdomains
    if payload.schedule_enabled is not None:
        scope.schedule_enabled = payload.schedule_enabled
    if payload.interval_hours is not None:
        scope.schedule_interval_hours = payload.interval_hours
    await save_scope(db, project.id, scope)
    add_audit(
        db,
        action="discovery.settings_updated",
        user_id=ctx.user.id,
        entity_type="project",
        entity_id=project.id,
        ip_address=_ip(request),
        details={
            "allow_subdomains": scope.allow_subdomains,
            "schedule_enabled": scope.schedule_enabled,
            "interval_hours": scope.schedule_interval_hours,
        },
    )
    await db.commit()
    return verification_payload(project, scope, settings)


@router.post("/projects/{project_id}/discovery/verify-domain")
async def verify_project_domain(
    project_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await get_project_or_404(db, project_id)
    settings = request.app.state.settings
    scope, method = await verify_domain(db, project, settings, request.app.state.secret_box)
    if method is not None and scope.verified:
        add_audit(
            db,
            action="discovery.domain_verified",
            user_id=ctx.user.id,
            entity_type="project",
            entity_id=project.id,
            ip_address=_ip(request),
            details={"method": method, "hosts": scope.hosts},
        )
    await db.commit()
    payload = verification_payload(project, scope, settings)
    payload["verified_now"] = method is not None
    payload["method"] = method or scope.verification_method
    return payload


@router.get("/discovery/runs/{run_id}")
async def get_discovery_run(
    run_id: UUID,
    request: Request,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    run = await get_run_or_404(db, run_id)
    project = await get_project_or_404(db, run.project_id)
    candidates = await load_candidates(db, run_id)
    scope = await get_scope(db, project, request.app.state.settings)
    return serialize_run(run, candidates, scope=scope)


@router.get("/discovery/runs/{run_id}/candidates")
async def list_discovery_candidates(
    run_id: UUID,
    change_type: str | None = None,
    approval_status: str | None = None,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_run_or_404(db, run_id)
    candidates = await load_candidates(db, run_id)
    items = [serialize_candidate(item) for item in candidates]
    if change_type:
        items = [item for item in items if item["change_type"] == change_type]
    if approval_status:
        items = [item for item in items if item["approval_status"] == approval_status]
    return {"items": items, "total": len(items)}


@router.post("/discovery/runs/{run_id}/cancel")
async def cancel_run(
    run_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    run = await get_run_or_404(db, run_id)
    try:
        await cancel_discovery_run(db, run)
    except ConflictError:
        raise
    add_audit(
        db,
        action="discovery.cancelled",
        user_id=ctx.user.id,
        entity_type="discovery_run",
        entity_id=run.id,
        ip_address=_ip(request),
    )
    await db.commit()
    await _publish(
        request,
        {"type": "discovery.cancelled", "project_id": str(run.project_id), "run_id": str(run.id)},
    )
    return serialize_run(run)


@router.post("/discovery/runs/{run_id}/apply")
async def apply_run(
    run_id: UUID,
    payload: ApplyDiscoveryRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    run = await get_run_or_404(db, run_id)
    project = await get_project_or_404(db, run.project_id)
    settings = request.app.state.settings
    scope = await get_scope(db, project, settings)
    if payload.activate and not scope.verified:
        raise AppError(
            "domain_not_verified",
            "Verify domain ownership before activating monitoring. You can still add endpoints as paused with activate=false.",
            status_code=403,
            details={"hosts": scope.hosts, "verification_required": True},
        )
    counts = await apply_discovery_candidates(
            db,
            run,
            project,
            settings,
            candidate_ids=payload.candidate_ids,
            activate=payload.activate,
            activate_unsafe=payload.activate_unsafe,
            audit_user_id=ctx.user.id,
            ip_address=_ip(request),
        )
    await db.commit()
    candidates = await load_candidates(db, run_id)
    await _publish(
        request,
        {
            "type": "discovery.applied",
            "project_id": str(project.id),
            "run_id": str(run.id),
            "counts": counts,
        },
    )
    return {
        **counts,
        "run": serialize_run(run, scope=scope),
        "items": [serialize_candidate(item) for item in candidates],
    }


@router.post("/discovery/runs/{run_id}/reject")
async def reject_run_candidates(
    run_id: UUID,
    payload: RejectDiscoveryRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    run = await get_run_or_404(db, run_id)
    if run.status not in {"completed", "failed", "cancelled"}:
        raise ConflictError("discovery_in_progress", "Wait for the discovery run to finish before rejecting candidates")
    counts = await reject_discovery_candidates(db, run, candidate_ids=payload.candidate_ids)
    add_audit(
        db,
        action="discovery.rejected",
        user_id=ctx.user.id,
        entity_type="discovery_run",
        entity_id=run.id,
        ip_address=_ip(request),
        details=counts,
    )
    await db.commit()
    candidates = await load_candidates(db, run_id)
    return {
        **counts,
        "items": [serialize_candidate(item) for item in candidates],
    }
