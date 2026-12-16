from __future__ import annotations

import asyncio
import logging
import re
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.auth import add_audit
from apimon.core.config import Settings
from apimon.core.errors import AppError, NotFoundError
from apimon.core.security.crypto import SecretBox
from apimon.core.time import utcnow
from apimon.db.models import Endpoint, Project, ScanDiff, ScanRun
from apimon.scanner.llm import LLMConfig
from apimon.scanner.models import ScanError, ScanResult
from apimon.scanner.persistence import apply_initial_scan, create_rescan_diffs
from apimon.scanner.pipeline import scan_repository

logger = logging.getLogger("apimon.scanner.service")


def sanitize_source_ref(source_ref: str) -> str:
    return re.sub(r"https://[^@\s]+@", "https://", source_ref)[:600]


def validate_source_ref_for_api(source_ref: str, settings: Settings) -> None:
    if not source_ref:
        return
    if source_ref.startswith("https://github.com/"):
        return
    if source_ref.startswith(("http://", "https://")):
        raise AppError("invalid_source", "Only https://github.com repository URLs are supported", status_code=400)
    if settings.test_mode:
        return
    raise AppError(
        "invalid_source",
        "API scans accept GitHub URLs or uploaded ZIP archives. Use the CLI for local folders.",
        status_code=400,
    )


def _llm_config_from_request(payload: dict | None) -> LLMConfig | None:
    if not payload or not payload.get("enabled"):
        return None
    api_key = payload.get("api_key") or ""
    model = payload.get("model") or ""
    if not api_key or not model:
        raise AppError("invalid_llm_config", "LLM fallback requires an API key and model", status_code=422)
    return LLMConfig(
        api_key=api_key,
        model=model,
        base_url=payload.get("base_url") or "https://api.openai.com/v1",
    )


async def perform_project_scan(
    session: AsyncSession,
    project: Project,
    settings: Settings,
    *,
    source_ref: str | None = None,
    branch: str | None = None,
    github_token: str | None = None,
    llm_config: LLMConfig | None = None,
    secret_box: SecretBox | None = None,
    audit_user_id: UUID | None = None,
    ip_address: str | None = None,
    display_source: str | None = None,
) -> tuple[ScanRun, list[ScanDiff]]:
    source = (source_ref or project.repo_url or "").strip()
    if not source:
        raise AppError("missing_source", "No repository URL or local source was provided", status_code=400)
    token = github_token
    if token is None and project.github_token_encrypted and secret_box is not None:
        token = secret_box.decrypt(project.github_token_encrypted)
    effective_branch = branch if branch is not None else project.default_branch
    scan_run = ScanRun(
        project_id=project.id,
        source_ref=display_source or sanitize_source_ref(source),
        branch=effective_branch if source.startswith(("http://", "https://")) else None,
        status="running",
    )
    session.add(scan_run)
    await session.commit()

    try:
        result: ScanResult = await asyncio.to_thread(
            scan_repository,
            source,
            github_token=token,
            branch=effective_branch if source.startswith(("http://", "https://")) else None,
            llm_config=llm_config,
        )
    except ScanError as exc:
        scan_run.status = "failed"
        scan_run.error = exc.message
        scan_run.finished_at = utcnow()
        await session.commit()
        raise
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("Unexpected scanner failure")
        scan_run.status = "failed"
        scan_run.error = "Unexpected scanner failure"
        scan_run.finished_at = utcnow()
        await session.commit()
        raise ScanError("Repository scan failed unexpectedly") from exc

    initial = (
        await session.execute(
            select(func.count())
            .select_from(Endpoint)
            .where(Endpoint.project_id == project.id, Endpoint.deleted_at.is_(None))
        )
    ).scalar_one() == 0
    scan_run.files_scanned = result.files_scanned
    scan_run.endpoint_count = len(result.endpoints)
    scan_run.warnings = result.warnings
    scan_run.status = "completed"
    scan_run.finished_at = utcnow()
    scan_run.stats = {
        **result.stats,
        "stack": result.stack,
        "languages": result.languages,
        "manifests": result.manifests,
        "health_paths": result.health_paths,
        "initial": initial,
    }
    if not project.base_url and result.base_url_hint:
        project.base_url = result.base_url_hint
    if effective_branch and not project.default_branch and source.startswith(("http://", "https://")):
        project.default_branch = effective_branch

    if initial:
        diffs = await apply_initial_scan(session, project, result, scan_run)
    else:
        diffs = await create_rescan_diffs(session, project, result, scan_run)
    add_audit(
        session,
        action="scan.completed",
        user_id=audit_user_id,
        entity_type="scan_run",
        entity_id=scan_run.id,
        ip_address=ip_address,
        details={
            "project_id": str(project.id),
            "initial": initial,
            "endpoints": len(result.endpoints),
            "pending_diffs": sum(1 for d in diffs if d.status == "pending"),
        },
    )
    await session.commit()
    return scan_run, diffs


async def run_project_scan_by_id(app, project_id: UUID, *, branch: str | None = None) -> None:  # type: ignore[no-untyped-def]
    """Background helper used by GitHub webhooks."""
    try:
        async with app.state.session_factory() as session:
            project = await session.get(Project, project_id)
            if project is None or project.deleted_at is not None:
                return
            await perform_project_scan(
                session,
                project,
                app.state.settings,
                branch=branch,
                secret_box=app.state.secret_box,
            )
    except Exception:
        logger.exception("Background scan failed for project %s", project_id)


async def get_project_or_404(session: AsyncSession, project_id: UUID) -> Project:
    project = (
        await session.execute(
            select(Project).where(Project.id == project_id, Project.deleted_at.is_(None))
        )
    ).scalar_one_or_none()
    if project is None:
        raise NotFoundError("Project", project_id)
    return project
