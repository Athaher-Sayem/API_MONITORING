from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.security.tokens import generate_api_key, hash_token
from apimon.core.time import utcnow
from apimon.db.models import ApiKey, Project

API_KEY_KINDS = {"sdk": {"ingest:write"}, "public_api": {"api:read"}}


async def create_project_api_key(
    session: AsyncSession,
    *,
    project_id: UUID,
    name: str,
    kind: str,
    scopes: list[str] | None = None,
) -> tuple[ApiKey, str]:
    allowed = API_KEY_KINDS.get(kind)
    if allowed is None:
        raise ValueError("Unsupported API key kind")
    requested = list(dict.fromkeys(scopes or sorted(allowed)))
    if not requested or any(scope not in allowed for scope in requested):
        raise ValueError("Invalid scopes for this API key kind")
    prefix_seed = "apm_sdk" if kind == "sdk" else "apm_pub"
    raw_key, display_prefix, key_hash = generate_api_key(prefix_seed)
    key = ApiKey(
        project_id=project_id,
        name=name.strip(),
        prefix=display_prefix,
        key_hash=key_hash,
        kind=kind,
        scopes=requested,
        is_active=True,
    )
    session.add(key)
    await session.flush()
    return key, raw_key


async def authenticate_api_key(
    session: AsyncSession,
    raw_key: str | None,
    *,
    kind: str,
    required_scope: str | None = None,
    now: datetime | None = None,
) -> tuple[ApiKey, Project] | None:
    if not raw_key or len(raw_key) > 300:
        return None
    key = (
        await session.execute(select(ApiKey).where(ApiKey.key_hash == hash_token(raw_key)))
    ).scalar_one_or_none()
    if key is None or not key.is_active or key.revoked_at is not None or key.kind != kind:
        return None
    if required_scope and required_scope not in (key.scopes or []):
        return None
    if key.project_id is None:
        return None
    project = await session.get(Project, key.project_id)
    if project is None or project.deleted_at is not None:
        return None
    key.last_used_at = now or utcnow()
    return key, project


def serialize_api_key(key: ApiKey) -> dict:
    from apimon.core.time import isoformat

    return {
        "id": str(key.id),
        "project_id": str(key.project_id) if key.project_id else None,
        "name": key.name,
        "prefix": key.prefix,
        "kind": key.kind,
        "scopes": key.scopes or [],
        "is_active": bool(key.is_active and key.revoked_at is None),
        "last_used_at": isoformat(key.last_used_at),
        "created_at": isoformat(key.created_at),
        "revoked_at": isoformat(key.revoked_at),
    }
