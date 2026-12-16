from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.errors import AppError, ConflictError, NotFoundError
from apimon.core.security.passwords import hash_password, validate_password, verify_password
from apimon.core.security.tokens import generate_token, hash_token
from apimon.core.time import utcnow
from apimon.db.enums import Role
from apimon.db.models import AuditLog, Session, User


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def count_users(db: AsyncSession) -> int:
    return int((await db.execute(select(func.count()).select_from(User))).scalar_one())


async def create_user(
    db: AsyncSession,
    *,
    name: str,
    email: str,
    password: str,
    role: str | Role = Role.VIEWER,
    commit: bool = True,
) -> User:
    email = normalize_email(email)
    existing = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("email_taken", "An account with this email already exists")
    issues = validate_password(password)
    if issues:
        raise AppError("weak_password", "; ".join(issues), status_code=422)
    user = User(
        name=name.strip(),
        email=email,
        password_hash=hash_password(password),
        role=Role(role).value,
        is_active=True,
    )
    db.add(user)
    await db.flush()
    if commit:
        await db.commit()
        await db.refresh(user)
    return user


async def authenticate(db: AsyncSession, email: str, password: str) -> User | None:
    email = normalize_email(email)
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None or not user.is_active or not verify_password(password, user.password_hash):
        return None
    user.last_login_at = utcnow()
    return user


async def create_session(
    db: AsyncSession,
    user: User,
    *,
    ttl_hours: int,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[Session, str]:
    raw_token = generate_token()
    now = utcnow()
    session_obj = Session(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        csrf_token=generate_token(24),
        expires_at=now + timedelta(hours=ttl_hours),
        ip_address=ip_address,
        user_agent=(user_agent or "")[:400] or None,
    )
    db.add(session_obj)
    await db.flush()
    return session_obj, raw_token


async def revoke_session(db: AsyncSession, session_obj: Session) -> None:
    session_obj.revoked_at = utcnow()
    await db.flush()


async def revoke_all_sessions(db: AsyncSession, user_id, *, except_session_id=None) -> None:  # type: ignore[no-untyped-def]
    stmt = update(Session).where(Session.user_id == user_id, Session.revoked_at.is_(None))
    if except_session_id is not None:
        stmt = stmt.where(Session.id != except_session_id)
    await db.execute(stmt.values(revoked_at=utcnow()))


async def change_password(db: AsyncSession, user: User, current_password: str, new_password: str) -> None:
    if not verify_password(current_password, user.password_hash):
        raise AppError("invalid_password", "Current password is incorrect", status_code=400)
    issues = validate_password(new_password)
    if issues:
        raise AppError("weak_password", "; ".join(issues), status_code=422)
    user.password_hash = hash_password(new_password)
    await db.flush()


async def get_user(db: AsyncSession, user_id) -> User:  # type: ignore[no-untyped-def]
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("User", user_id)
    return user


def add_audit(
    db: AsyncSession,
    *,
    action: str,
    user_id=None,  # type: ignore[no-untyped-def]
    entity_type: str | None = None,
    entity_id=None,  # type: ignore[no-untyped-def]
    ip_address: str | None = None,
    details: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            user_id=user_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            ip_address=ip_address,
            details=details or {},
        )
    )
