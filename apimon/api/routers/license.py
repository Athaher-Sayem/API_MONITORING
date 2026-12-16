from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.auth import add_audit
from apimon.core.licensing import get_license_info, install_license_key, serialize_license_info
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.db.enums import Role

router = APIRouter(prefix="/api/v1/license", tags=["license"])


class LicenseInstallRequest(BaseModel):
    key: str = Field(min_length=20, max_length=20000)


@router.get("/status")
async def license_status(
    request: Request,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    info = await get_license_info(db, request.app.state.settings)
    await db.commit()
    return serialize_license_info(info)


@router.post("/install")
async def install_license(
    payload: LicenseInstallRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    info = await install_license_key(db, request.app.state.settings, payload.key, request.app.state.secret_box)
    add_audit(
        db,
        action="license.installed",
        user_id=ctx.user.id,
        entity_type="license",
        entity_id=info.license_id,
        ip_address=request.client.host if request.client else None,
        details={"plan": info.plan, "customer": info.customer_name},
    )
    await db.commit()
    return serialize_license_info(info)
