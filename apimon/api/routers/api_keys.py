from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.api_keys import create_project_api_key, serialize_api_key
from apimon.core.auth import add_audit
from apimon.core.errors import AppError, NotFoundError
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.core.time import utcnow
from apimon.db.enums import Role
from apimon.db.models import ApiKey
from apimon.scanner.service import get_project_or_404

router = APIRouter(prefix="/api/v1", tags=["api-keys"])


class ApiKeyCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["sdk", "public_api"] = "sdk"
    scopes: list[str] = Field(default_factory=list)


@router.get("/projects/{project_id}/api-keys")
async def list_api_keys(
    project_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    rows = (
        await db.execute(
            select(ApiKey).where(ApiKey.project_id == project_id).order_by(ApiKey.created_at.desc())
        )
    ).scalars().all()
    return {"items": [serialize_api_key(row) for row in rows]}


@router.post("/projects/{project_id}/api-keys", status_code=201)
async def create_api_key(
    project_id: UUID,
    payload: ApiKeyCreateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    try:
        key, raw_key = await create_project_api_key(
            db, project_id=project_id, name=payload.name, kind=payload.kind, scopes=payload.scopes
        )
    except ValueError as exc:
        raise AppError("invalid_api_key", str(exc), status_code=422) from exc
    add_audit(
        db,
        action="api_key.created",
        user_id=ctx.user.id,
        entity_type="api_key",
        entity_id=key.id,
        ip_address=request.client.host if request.client else None,
        details={"kind": key.kind, "prefix": key.prefix},
    )
    await db.commit()
    return {**serialize_api_key(key), "raw_key": raw_key}


@router.delete("/api-keys/{key_id}", status_code=204)
async def revoke_api_key(
    key_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    key = await db.get(ApiKey, key_id)
    if key is None:
        raise NotFoundError("API key", key_id)
    key.is_active = False
    key.revoked_at = utcnow()
    add_audit(
        db,
        action="api_key.revoked",
        user_id=ctx.user.id,
        entity_type="api_key",
        entity_id=key.id,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return Response(status_code=204)
