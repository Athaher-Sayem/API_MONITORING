from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.api.schemas import (
    ChangePasswordRequest,
    LoginRequest,
    SetupRequest,
    TotpDisableRequest,
    TotpEnableRequest,
    serialize_user,
)
from apimon.core import auth as auth_service
from apimon.core.branding import PRODUCT_NAME
from apimon.core.errors import AppError, AuthError, ConflictError, NotFoundError, RateLimitError
from apimon.core.security.passwords import verify_password
from apimon.core.security.sessions import (
    AuthContext,
    get_auth_context,
    get_db,
    require_auth,
)
from apimon.core.security.totp import (
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_totp_secret,
    provisioning_uri,
    verify_totp,
)
from apimon.core.time import isoformat, utcnow
from apimon.db.enums import Role
from apimon.db.models import Session, User

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _set_session_cookie(response: Response, request: Request, raw_token: str) -> None:
    settings = request.app.state.settings
    secure = settings.base_url.startswith("https://")
    response.set_cookie(
        key=settings.session_cookie,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=secure,
        max_age=settings.session_ttl_hours * 3600,
        path="/",
    )


@router.get("/setup-status")
async def setup_status(request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, bool]:
    demo_mode = bool(request.app.state.settings.demo_mode)
    needs_setup = (not demo_mode) and await auth_service.count_users(db) == 0
    return {"needs_setup": needs_setup, "demo_mode": demo_mode}


@router.post("/demo-login")
async def demo_login(request: Request, response: Response, db: AsyncSession = Depends(get_db)) -> dict:
    """Local demo convenience: sign in as the seeded demo owner only when demo mode is enabled."""
    settings = request.app.state.settings
    if not settings.demo_mode:
        raise ConflictError("demo_disabled", "Demo mode is not enabled on this server")
    user = (await db.execute(select(User).where(User.email == "demo@apimon.local", User.is_active.is_(True)))).scalar_one_or_none()
    if user is None:
        raise AuthError("Demo workspace is not ready", code="demo_unavailable")
    session_obj, raw_token = await auth_service.create_session(
        db, user, ttl_hours=24, ip_address=_client_ip(request), user_agent=request.headers.get("user-agent")
    )
    await db.commit()
    _set_session_cookie(response, request, raw_token)
    return {"user": serialize_user(user), "csrf_token": session_obj.csrf_token}


@router.post("/setup", status_code=201)
async def setup(
    payload: SetupRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    if await auth_service.count_users(db) > 0:
        raise ConflictError("setup_complete", "Initial setup has already been completed")
    settings = request.app.state.settings
    user = await auth_service.create_user(
        db, name=payload.name, email=payload.email, password=payload.password, role=Role.OWNER, commit=False
    )
    session_obj, raw_token = await auth_service.create_session(
        db,
        user,
        ttl_hours=settings.session_ttl_hours,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    auth_service.add_audit(
        db,
        action="user.setup",
        user_id=user.id,
        entity_type="user",
        entity_id=user.id,
        ip_address=_client_ip(request),
    )
    await db.commit()
    _set_session_cookie(response, request, raw_token)
    return {"user": serialize_user(user), "csrf_token": session_obj.csrf_token}


@router.post("/login")
async def login(payload: LoginRequest, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    limiter = request.app.state.login_limiter
    key = f"{_client_ip(request) or 'unknown'}:{payload.email.strip().lower()}"
    if not limiter.check(key):
        raise RateLimitError("Too many login attempts. Try again later.", limiter.retry_after(key))
    user = await auth_service.authenticate(db, payload.email, payload.password)
    if user is None:
        auth_service.add_audit(
            db,
            action="auth.login_failed",
            ip_address=_client_ip(request),
            details={"email": payload.email.strip().lower()},
        )
        await db.commit()
        raise AuthError("Invalid email or password", code="invalid_credentials")
    settings = request.app.state.settings
    limiter.reset(key)
    session_obj, raw_token = await auth_service.create_session(
        db,
        user,
        ttl_hours=settings.session_ttl_hours,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    auth_service.add_audit(db, action="auth.login", user_id=user.id, ip_address=_client_ip(request))
    await db.commit()
    _set_session_cookie(response, request, raw_token)
    return {"user": serialize_user(user), "csrf_token": session_obj.csrf_token}


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    ctx: AuthContext = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await auth_service.revoke_session(db, ctx.session)
    auth_service.add_audit(db, action="auth.logout", user_id=ctx.user.id, ip_address=_client_ip(request))
    await db.commit()
    response = Response(status_code=204)
    response.delete_cookie(request.app.state.settings.session_cookie, path="/")
    return response


@router.get("/me")
async def me(ctx: AuthContext = Depends(get_auth_context)) -> dict:
    return {"user": serialize_user(ctx.user), "csrf_token": ctx.session.csrf_token}


@router.post("/change-password", status_code=204)
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    ctx: AuthContext = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await auth_service.change_password(db, ctx.user, payload.current_password, payload.new_password)
    await auth_service.revoke_all_sessions(db, ctx.user.id, except_session_id=ctx.session.id)
    auth_service.add_audit(db, action="auth.password_changed", user_id=ctx.user.id, ip_address=_client_ip(request))
    await db.commit()
    return Response(status_code=204)


@router.get("/sessions")
async def list_sessions(ctx: AuthContext = Depends(get_auth_context), db: AsyncSession = Depends(get_db)) -> dict:
    rows = (
        await db.execute(
            select(Session).where(Session.user_id == ctx.user.id).order_by(Session.created_at.desc()).limit(50)
        )
    ).scalars().all()
    items = [
        {
            "id": str(s.id),
            "current": s.id == ctx.session.id,
            "ip_address": s.ip_address,
            "user_agent": s.user_agent,
            "created_at": isoformat(s.created_at),
            "last_seen_at": isoformat(s.last_seen_at),
            "expires_at": isoformat(s.expires_at),
            "revoked": s.revoked_at is not None,
        }
        for s in rows
    ]
    return {"items": items}


@router.delete("/sessions/{session_id}", status_code=204)
async def revoke_session_by_id(
    session_id: str,
    ctx: AuthContext = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> Response:
    from uuid import UUID

    try:
        sid = UUID(session_id)
    except ValueError as exc:
        raise NotFoundError("Session", session_id) from exc
    row = (await db.execute(select(Session).where(Session.id == sid, Session.user_id == ctx.user.id))).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Session", session_id)
    row.revoked_at = utcnow()
    await db.commit()
    return Response(status_code=204)


@router.post("/totp/setup")
async def totp_setup(request: Request, ctx: AuthContext = Depends(require_auth), db: AsyncSession = Depends(get_db)) -> dict:
    if ctx.user.totp_enabled:
        raise ConflictError("totp_enabled", "Two-factor authentication is already enabled")
    secret = generate_totp_secret()
    ctx.user.totp_secret_encrypted = encrypt_totp_secret(request.app.state.secret_box, secret)
    await db.commit()
    return {
        "secret": secret,
        "otpauth_uri": provisioning_uri(secret, ctx.user.email, PRODUCT_NAME),
    }


@router.post("/totp/enable")
async def totp_enable(
    payload: TotpEnableRequest,
    request: Request,
    ctx: AuthContext = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if not ctx.user.totp_secret_encrypted:
        raise AppError("totp_not_setup", "Start TOTP setup first", status_code=400)
    secret = decrypt_totp_secret(request.app.state.secret_box, ctx.user.totp_secret_encrypted)
    if not verify_totp(secret, payload.code):
        raise AppError("invalid_totp_code", "Verification code is invalid", status_code=400)
    ctx.user.totp_enabled = True
    auth_service.add_audit(db, action="auth.totp_enabled", user_id=ctx.user.id)
    await db.commit()
    return {"enabled": True}


@router.post("/totp/disable", status_code=204)
async def totp_disable(
    payload: TotpDisableRequest,
    ctx: AuthContext = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> Response:
    if not verify_password(payload.password, ctx.user.password_hash):
        raise AppError("invalid_password", "Password is incorrect", status_code=400)
    ctx.user.totp_enabled = False
    ctx.user.totp_secret_encrypted = None
    auth_service.add_audit(db, action="auth.totp_disabled", user_id=ctx.user.id)
    await db.commit()
    return Response(status_code=204)
