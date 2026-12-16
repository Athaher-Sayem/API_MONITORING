from __future__ import annotations

from typing import Any, Literal
from urllib.parse import urlparse
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.alerts.defaults import create_default_rules
from apimon.core.auth import add_audit
from apimon.core.errors import AppError, ConflictError, NotFoundError
from apimon.core.project_auth import validate_and_encrypt_auth
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.core.security.tokens import generate_token
from apimon.core.time import isoformat, utcnow
from apimon.db.enums import Role
from apimon.db.models import Endpoint, Incident, Project, SavedView, ScanDiff, ScanRun, Service
from apimon.scanner.persistence import serialize_scan
from apimon.scanner.service import (
    _llm_config_from_request,
    get_project_or_404,
    perform_project_scan,
    validate_source_ref_for_api,
)

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


class ProjectCreateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    repo_url: str | None = Field(default=None, max_length=600)
    base_url: str | None = Field(default=None, max_length=600)
    default_branch: str | None = Field(default=None, max_length=160)
    github_token: str | None = None
    auth_type: Literal["none", "bearer", "api_key", "basic"] = "none"
    auth_config: dict[str, Any] | None = None


class ProjectUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    repo_url: str | None = Field(default=None, max_length=600)
    base_url: str | None = Field(default=None, max_length=600)
    default_branch: str | None = Field(default=None, max_length=160)
    github_token: str | None = None
    auth_type: Literal["none", "bearer", "api_key", "basic"] | None = None
    auth_config: dict[str, Any] | None = None


class LLMRequest(BaseModel):
    enabled: bool = False
    api_key: str | None = None
    model: str | None = None
    base_url: str | None = None


class ScanRequest(BaseModel):
    source_ref: str | None = None
    branch: str | None = None
    github_token: str | None = None
    llm: LLMRequest | None = None


class SavedViewRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    page: str = Field(default="endpoints", max_length=40)
    config: dict[str, Any] = Field(default_factory=dict)


def _derive_project_name(repo_url: str | None) -> str:
    if repo_url:
        path = urlparse(repo_url).path.strip("/")
        if path:
            return path.rsplit("/", 1)[-1].removesuffix(".git")[:160] or "Untitled API"
    return "Untitled API"


def _validate_http_url(url: str | None, field: str) -> None:
    if not url:
        return
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AppError("invalid_url", f"{field} must be a valid http(s) URL", status_code=422)


async def serialize_project(
    session: AsyncSession,
    project: Project,
    settings: Any,
    *,
    webhook_secret: str | None = None,
) -> dict[str, Any]:
    endpoint_count = int(
        (
            await session.execute(
                select(func.count())
                .select_from(Endpoint)
                .where(Endpoint.project_id == project.id, Endpoint.deleted_at.is_(None))
            )
        ).scalar_one()
    )
    service_count = int(
        (
            await session.execute(
                select(func.count())
                .select_from(Service)
                .where(Service.project_id == project.id, Service.deleted_at.is_(None))
            )
        ).scalar_one()
    )
    open_incidents = int(
        (
            await session.execute(
                select(func.count())
                .select_from(Incident)
                .where(Incident.project_id == project.id, Incident.status != "resolved")
            )
        ).scalar_one()
    )
    payload: dict[str, Any] = {
        "id": str(project.id),
        "name": project.name,
        "repo_url": project.repo_url,
        "repo_provider": project.repo_provider,
        "default_branch": project.default_branch,
        "base_url": project.base_url,
        "auth_type": project.auth_type,
        "auth_configured": bool(project.auth_config_encrypted),
        "github_token_configured": bool(project.github_token_encrypted),
        "is_demo": project.is_demo,
        "endpoint_count": endpoint_count,
        "service_count": service_count,
        "open_incident_count": open_incidents,
        "webhook_url": f"{settings.base_url.rstrip('/')}/api/v1/webhooks/github/{project.id}",
        "created_at": isoformat(project.created_at),
        "updated_at": isoformat(project.updated_at),
    }
    if webhook_secret is not None:
        payload["webhook_secret"] = webhook_secret
    return payload


@router.get("")
async def list_projects(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    base = select(Project).where(Project.deleted_at.is_(None))
    total = int(
        (await db.execute(select(func.count()).select_from(Project).where(Project.deleted_at.is_(None)))).scalar_one()
    )
    rows = (
        await db.execute(base.order_by(Project.created_at.desc()).limit(page_size).offset((page - 1) * page_size))
    ).scalars().all()
    items = [await serialize_project(db, p, request.app.state.settings) for p in rows]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("", status_code=201)
async def create_project(
    payload: ProjectCreateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    settings = request.app.state.settings
    from apimon.core.licensing import enforce_limit

    await enforce_limit(db, settings, "projects")
    if payload.repo_url:
        validate_source_ref_for_api(payload.repo_url, settings)
    _validate_http_url(payload.base_url, "base_url")
    box = request.app.state.secret_box
    auth_encrypted = validate_and_encrypt_auth(box, payload.auth_type, payload.auth_config) if payload.auth_type != "none" or payload.auth_config else None
    webhook_secret = generate_token(24)
    project = Project(
        name=(payload.name or _derive_project_name(payload.repo_url)).strip() or "Untitled API",
        repo_url=payload.repo_url.strip() if payload.repo_url else None,
        repo_provider="github" if payload.repo_url and "github.com" in payload.repo_url else None,
        default_branch=payload.default_branch or ("main" if payload.repo_url else None),
        base_url=payload.base_url.rstrip("/") if payload.base_url else None,
        auth_type=payload.auth_type,
        auth_config_encrypted=auth_encrypted,
        github_token_encrypted=box.encrypt(payload.github_token) if payload.github_token else None,
        webhook_secret_encrypted=box.encrypt(webhook_secret),
    )
    db.add(project)
    await db.flush()
    await create_default_rules(db, project)
    add_audit(
        db,
        action="project.created",
        user_id=ctx.user.id,
        entity_type="project",
        entity_id=project.id,
        ip_address=request.client.host if request.client else None,
        details={"name": project.name},
    )
    await db.commit()
    return await serialize_project(db, project, settings, webhook_secret=webhook_secret)


@router.get("/{project_id}")
async def get_project(
    project_id: UUID,
    request: Request,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await get_project_or_404(db, project_id)
    return await serialize_project(db, project, request.app.state.settings)


@router.patch("/{project_id}")
async def update_project(
    project_id: UUID,
    payload: ProjectUpdateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await get_project_or_404(db, project_id)
    settings = request.app.state.settings
    box = request.app.state.secret_box
    data = payload.model_dump(exclude_unset=True)
    if "repo_url" in data and data["repo_url"]:
        validate_source_ref_for_api(data["repo_url"], settings)
    if "base_url" in data:
        _validate_http_url(data["base_url"], "base_url")
    if "name" in data and data["name"] is not None:
        project.name = data["name"].strip()
    if "repo_url" in data:
        project.repo_url = data["repo_url"].strip() if data["repo_url"] else None
        project.repo_provider = "github" if project.repo_url and "github.com" in project.repo_url else None
    if "base_url" in data:
        project.base_url = data["base_url"].rstrip("/") if data["base_url"] else None
    if "default_branch" in data:
        project.default_branch = data["default_branch"] or None
    if payload.github_token is not None:
        project.github_token_encrypted = box.encrypt(payload.github_token) if payload.github_token else None
    if payload.auth_type is not None:
        if payload.auth_type == "none":
            project.auth_type = "none"
            project.auth_config_encrypted = None
        else:
            if payload.auth_config is None and not project.auth_config_encrypted:
                raise AppError("invalid_auth_config", "Authentication configuration is required", status_code=422)
            if payload.auth_config is not None:
                project.auth_config_encrypted = validate_and_encrypt_auth(box, payload.auth_type, payload.auth_config)
            project.auth_type = payload.auth_type
    elif payload.auth_config is not None:
        project.auth_config_encrypted = validate_and_encrypt_auth(box, project.auth_type, payload.auth_config)
    project.updated_at = utcnow()
    add_audit(
        db,
        action="project.updated",
        user_id=ctx.user.id,
        entity_type="project",
        entity_id=project.id,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return await serialize_project(db, project, settings)


@router.delete("/{project_id}", status_code=204)
async def delete_project(
    project_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> None:
    project = await get_project_or_404(db, project_id)
    project.deleted_at = utcnow()
    add_audit(db, action="project.deleted", user_id=ctx.user.id, entity_type="project", entity_id=project.id)
    await db.commit()


@router.post("/{project_id}/webhook-secret")
async def rotate_webhook_secret(
    project_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await get_project_or_404(db, project_id)
    secret = generate_token(24)
    project.webhook_secret_encrypted = request.app.state.secret_box.encrypt(secret)
    add_audit(db, action="project.webhook_secret_rotated", user_id=ctx.user.id, entity_type="project", entity_id=project.id)
    await db.commit()
    return {
        "webhook_secret": secret,
        "webhook_url": f"{request.app.state.settings.base_url.rstrip('/')}/api/v1/webhooks/github/{project.id}",
    }


@router.post("/{project_id}/scans")
async def trigger_scan(
    project_id: UUID,
    payload: ScanRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await get_project_or_404(db, project_id)
    settings = request.app.state.settings
    if payload.source_ref:
        validate_source_ref_for_api(payload.source_ref, settings)
    llm_config = _llm_config_from_request(payload.llm.model_dump() if payload.llm else None)
    box = request.app.state.secret_box
    if payload.github_token:
        project.github_token_encrypted = box.encrypt(payload.github_token)
    scan, diffs = await perform_project_scan(
        db,
        project,
        settings,
        source_ref=payload.source_ref or project.repo_url,
        branch=payload.branch,
        github_token=payload.github_token,
        llm_config=llm_config,
        secret_box=box,
        audit_user_id=ctx.user.id,
        ip_address=request.client.host if request.client else None,
    )
    return serialize_scan(scan, diffs)


@router.post("/{project_id}/scans/upload")
async def upload_scan_archive(
    project_id: UUID,
    request: Request,
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await get_project_or_404(db, project_id)
    if not (file.filename or "").lower().endswith(".zip"):
        raise AppError("invalid_archive", "Only ZIP archives are supported", status_code=400)
    data = await file.read(26 * 1024 * 1024 + 1)
    if len(data) > 25 * 1024 * 1024:
        raise AppError("archive_too_large", "ZIP archive exceeds the 25 MB upload limit", status_code=413)
    settings = request.app.state.settings
    tmp_dir = settings.ensure_dirs() / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    archive_path = tmp_dir / f"upload-{uuid4().hex}.zip"
    archive_path.write_bytes(data)
    try:
        scan, diffs = await perform_project_scan(
            db,
            project,
            settings,
            source_ref=str(archive_path),
            secret_box=request.app.state.secret_box,
            audit_user_id=ctx.user.id,
            ip_address=request.client.host if request.client else None,
            display_source=f"upload:{file.filename}",
        )
    finally:
        archive_path.unlink(missing_ok=True)
    return serialize_scan(scan, diffs)


@router.get("/{project_id}/scans")
async def list_project_scans(
    project_id: UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    total = int(
        (await db.execute(select(func.count()).select_from(ScanRun).where(ScanRun.project_id == project_id))).scalar_one()
    )
    rows = (
        await db.execute(
            select(ScanRun)
            .where(ScanRun.project_id == project_id)
            .order_by(ScanRun.started_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()
    items = []
    for scan in rows:
        diffs = (
            await db.execute(select(ScanDiff).where(ScanDiff.scan_run_id == scan.id).order_by(ScanDiff.created_at.asc()))
        ).scalars().all()
        items.append(serialize_scan(scan, list(diffs)))
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/{project_id}/saved-views")
async def list_saved_views(
    project_id: UUID,
    page: str | None = None,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    stmt = select(SavedView).where(SavedView.project_id == project_id)
    if page:
        stmt = stmt.where(SavedView.page == page)
    rows = (await db.execute(stmt.order_by(SavedView.created_at.asc()))).scalars().all()
    return {
        "items": [
            {"id": str(v.id), "project_id": str(v.project_id), "page": v.page, "name": v.name, "config": v.config, "created_at": isoformat(v.created_at)}
            for v in rows
        ]
    }


@router.post("/{project_id}/saved-views", status_code=201)
async def create_saved_view(
    project_id: UUID,
    payload: SavedViewRequest,
    ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    existing = (
        await db.execute(
            select(SavedView).where(
                SavedView.project_id == project_id,
                SavedView.page == payload.page,
                SavedView.name == payload.name,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("saved_view_exists", "A saved view with this name already exists on this page")
    view = SavedView(user_id=ctx.user.id, project_id=project_id, page=payload.page, name=payload.name, config=payload.config)
    db.add(view)
    await db.commit()
    return {"id": str(view.id), "project_id": str(view.project_id), "page": view.page, "name": view.name, "config": view.config, "created_at": isoformat(view.created_at)}


@router.delete("/{project_id}/saved-views/{view_id}", status_code=204)
async def delete_saved_view(
    project_id: UUID,
    view_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> None:
    view = (await db.execute(select(SavedView).where(SavedView.id == view_id, SavedView.project_id == project_id))).scalar_one_or_none()
    if view is None:
        raise NotFoundError("Saved view", view_id)
    await db.delete(view)
    await db.commit()
