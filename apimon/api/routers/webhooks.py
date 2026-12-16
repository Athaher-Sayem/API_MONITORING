from __future__ import annotations

import hashlib
import hmac
import json
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.errors import AppError, ForbiddenError, NotFoundError
from apimon.core.security.sessions import get_db
from apimon.db.models import Project
from apimon.scanner.service import run_project_scan_by_id

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])


@router.post("/github/{project_id}")
async def github_webhook(
    project_id: UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await db.get(Project, project_id)
    if project is None or project.deleted_at is not None:
        raise NotFoundError("Project", project_id)
    if not project.webhook_secret_encrypted:
        raise ForbiddenError("GitHub webhook is not configured for this project", code="invalid_signature")
    body = await request.body()
    if len(body) > 2_000_000:
        raise AppError("payload_too_large", "Webhook payload is too large", status_code=413)
    secret = request.app.state.secret_box.decrypt(project.webhook_secret_encrypted) or ""
    signature = request.headers.get("X-Hub-Signature-256", "")
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(signature, expected):
        raise ForbiddenError("Webhook signature is invalid", code="invalid_signature")
    event = request.headers.get("X-GitHub-Event", "")
    if event == "ping":
        return {"ok": True, "message": "pong"}
    if event != "push":
        return {"ok": True, "ignored": True, "event": event}
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception as exc:
        raise AppError("invalid_payload", "Webhook payload must be valid JSON", status_code=400) from exc
    ref = str(payload.get("ref") or "")
    branch = ref[len("refs/heads/") :] if ref.startswith("refs/heads/") else None
    default_branch = project.default_branch
    if branch and default_branch and branch != default_branch:
        return {"ok": True, "ignored": True, "reason": "branch does not match the monitored branch"}
    if not project.repo_url:
        return {"ok": True, "ignored": True, "reason": "project has no repository URL"}
    background_tasks.add_task(run_project_scan_by_id, request.app, project.id, branch=branch or default_branch)
    return {"ok": True, "accepted": True, "branch": branch or default_branch}
