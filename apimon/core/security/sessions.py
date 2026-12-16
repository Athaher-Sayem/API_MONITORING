from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.errors import AuthError, ForbiddenError
from apimon.core.security.tokens import constant_time_equals, generate_token, hash_token
from apimon.core.time import ensure_utc, utcnow
from apimon.db.enums import ROLE_RANK, Role
from apimon.db.models import Session, User

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass
class AuthContext:
    user: User
    session: Session


async def get_db(request: Request):  # type: ignore[no-untyped-def]
    async with request.app.state.session_factory() as session:
        yield session


async def get_auth_context(request: Request, db: AsyncSession = Depends(get_db)) -> AuthContext:
    settings = request.app.state.settings
    raw_token = request.cookies.get(settings.session_cookie)
    if not raw_token:
        raise AuthError()
    token_hash = hash_token(raw_token)
    stmt = select(Session, User).join(User, User.id == Session.user_id).where(Session.token_hash == token_hash)
    row = (await db.execute(stmt)).first()
    if row is None:
        raise AuthError("Session is invalid or expired")
    session_obj, user = row
    now = utcnow()
    expires_at = ensure_utc(session_obj.expires_at)
    if session_obj.revoked_at is not None or expires_at is None or expires_at <= now or not user.is_active:
        raise AuthError("Session is invalid or expired")
    session_obj.last_seen_at = now
    ctx = AuthContext(user=user, session=session_obj)
    request.state.auth = ctx
    return ctx


async def require_auth(request: Request, ctx: AuthContext = Depends(get_auth_context)) -> AuthContext:
    if request.method.upper() not in SAFE_METHODS:
        header = request.headers.get("X-CSRF-Token")
        if not constant_time_equals(header, ctx.session.csrf_token):
            raise ForbiddenError("CSRF token missing or invalid", code="csrf_failed")
    return ctx


def require_roles(*roles: Role):  # type: ignore[no-untyped-def]
    allowed = set(roles)

    async def dependency(ctx: AuthContext = Depends(require_auth)) -> AuthContext:
        if Role(ctx.user.role) not in allowed:
            raise ForbiddenError()
        return ctx

    return dependency


def require_min_role(min_role: Role):  # type: ignore[no-untyped-def]
    minimum = ROLE_RANK[min_role]

    async def dependency(ctx: AuthContext = Depends(require_auth)) -> AuthContext:
        if ROLE_RANK.get(Role(ctx.user.role), 0) < minimum:
            raise ForbiddenError()
        return ctx

    return dependency


def session_expiry(ttl_hours: int):  # type: ignore[no-untyped-def]
    return utcnow() + timedelta(hours=ttl_hours)


def new_session_tokens() -> tuple[str, str, str]:
    return generate_token(), hash_token("placeholder"), generate_token(24)
