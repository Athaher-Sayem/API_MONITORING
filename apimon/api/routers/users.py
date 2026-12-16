from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.api.schemas import UserCreateRequest, UserUpdateRequest, serialize_user
from apimon.core import auth as auth_service
from apimon.core.errors import ForbiddenError
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.db.enums import Role
from apimon.db.models import User

router = APIRouter(prefix="/api/v1/users", tags=["users"])


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("")
async def list_users(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    total = int((await db.execute(select(func.count()).select_from(User))).scalar_one())
    rows = (
        await db.execute(select(User).order_by(User.created_at.asc()).limit(page_size).offset((page - 1) * page_size))
    ).scalars().all()
    return {"items": [serialize_user(u) for u in rows], "total": total, "page": page, "page_size": page_size}


@router.post("", status_code=201)
async def create_user(
    payload: UserCreateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if payload.role == Role.OWNER and ctx.user.role != Role.OWNER:
        raise ForbiddenError("Only an owner can create another owner")
    user = await auth_service.create_user(
        db, name=payload.name, email=payload.email, password=payload.password, role=payload.role, commit=False
    )
    auth_service.add_audit(
        db,
        action="user.created",
        user_id=ctx.user.id,
        entity_type="user",
        entity_id=user.id,
        ip_address=_ip(request),
        details={"role": user.role},
    )
    await db.commit()
    return serialize_user(user)


@router.get("/{user_id}")
async def get_user(
    user_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return serialize_user(await auth_service.get_user(db, user_id))


@router.patch("/{user_id}")
async def update_user(
    user_id: UUID,
    payload: UserUpdateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    user = await auth_service.get_user(db, user_id)
    if user.role == Role.OWNER and ctx.user.role != Role.OWNER:
        raise ForbiddenError("Only an owner can modify an owner")
    if payload.role == Role.OWNER and ctx.user.role != Role.OWNER:
        raise ForbiddenError("Only an owner can assign the owner role")
    if user.id == ctx.user.id and payload.is_active is False:
        raise ForbiddenError("You cannot deactivate your own account")
    if user.role == Role.OWNER and payload.role not in (None, Role.OWNER):
        owners = int((await db.execute(select(func.count()).select_from(User).where(User.role == Role.OWNER, User.is_active.is_(True)))).scalar_one())
        if owners <= 1:
            raise ForbiddenError("At least one active owner is required")
    if payload.name is not None:
        user.name = payload.name.strip()
    if payload.role is not None:
        user.role = payload.role
    if payload.is_active is not None:
        user.is_active = payload.is_active
        if not payload.is_active:
            await auth_service.revoke_all_sessions(db, user.id)
    auth_service.add_audit(
        db,
        action="user.updated",
        user_id=ctx.user.id,
        entity_type="user",
        entity_id=user.id,
        ip_address=_ip(request),
        details=payload.model_dump(exclude_unset=True),
    )
    await db.commit()
    return serialize_user(user)


@router.delete("/{user_id}", status_code=204)
async def deactivate_user(
    user_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.OWNER)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    if user_id == ctx.user.id:
        raise ForbiddenError("You cannot deactivate your own account")
    user = await auth_service.get_user(db, user_id)
    if user.role == Role.OWNER:
        owners = int((await db.execute(select(func.count()).select_from(User).where(User.role == Role.OWNER, User.is_active.is_(True)))).scalar_one())
        if owners <= 1:
            raise ForbiddenError("At least one active owner is required")
    user.is_active = False
    await auth_service.revoke_all_sessions(db, user.id)
    auth_service.add_audit(
        db, action="user.deactivated", user_id=ctx.user.id, entity_type="user", entity_id=user.id, ip_address=_ip(request)
    )
    await db.commit()
    return Response(status_code=204)
