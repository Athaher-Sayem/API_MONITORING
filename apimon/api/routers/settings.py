from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.auth import add_audit
from apimon.core.branding import PRODUCT_NAME
from apimon.core.branding_service import (
    BRANDING_KEY,
    asset_path,
    build_branding_payload,
    get_branding_config,
)
from apimon.core.errors import AppError, NotFoundError
from apimon.core.licensing import get_license_info
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.db.enums import Role
from apimon.db.repositories import SettingRepository

router = APIRouter(prefix="/api/v1", tags=["settings", "branding"])

_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_ASSET_RULES: dict[str, dict[str, Any]] = {
    "logo": {
        "max_bytes": 512 * 1024,
        "extensions": {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/svg+xml": ".svg"},
    },
    "favicon": {
        "max_bytes": 256 * 1024,
        "extensions": {
            "image/png": ".png",
            "image/x-icon": ".ico",
            "image/vnd.microsoft.icon": ".ico",
            "image/svg+xml": ".svg",
            "application/octet-stream": ".ico",
        },
    },
}


class BrandingUpdateRequest(BaseModel):
    product_name: str = Field(min_length=1, max_length=60)
    accent: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    accent_2: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    remove_powered_by: bool = False


def _require_white_label(info: Any, detail: str) -> None:
    if not info.features.get("white_label"):
        raise AppError(
            "license_feature_required",
            f"{detail} requires a Pro or Business license.",
            status_code=402,
            details={"feature": "white_label", "plan": info.plan},
        )


def _sanitize_svg(data: bytes) -> bytes:
    text = data.decode("utf-8", errors="ignore")
    text = re.sub(r"(?is)<script.*?</script\s*>", "", text)
    text = re.sub(r"(?is)<foreignObject.*?</foreignObject\s*>", "", text)
    text = re.sub(r"(?is)\son[a-zA-Z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", text)
    text = re.sub(r"(?i)javascript\s*:", "", text)
    return text.encode("utf-8")


@router.get("/settings/branding")
async def get_branding_settings(
    request: Request,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await build_branding_payload(db, request.app.state.settings)


@router.put("/settings/branding")
async def update_branding_settings(
    payload: BrandingUpdateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    settings = request.app.state.settings
    info = await get_license_info(db, settings)
    product_name = payload.product_name.strip()
    if not product_name:
        raise AppError("invalid_branding", "Product name cannot be empty", status_code=422)
    white_label_change = product_name != PRODUCT_NAME or payload.remove_powered_by
    if white_label_change:
        _require_white_label(info, "Custom product name and removing the Powered by badge")
    config = await get_branding_config(db)
    config.update(
        {
            "product_name": product_name,
            "accent": payload.accent,
            "accent_2": payload.accent_2,
            "remove_powered_by": payload.remove_powered_by,
        }
    )
    await SettingRepository(db).set(BRANDING_KEY, config)
    add_audit(
        db,
        action="branding.updated",
        user_id=ctx.user.id,
        entity_type="settings",
        entity_id="branding",
        ip_address=request.client.host if request.client else None,
        details={"product_name": product_name, "accent": payload.accent, "remove_powered_by": payload.remove_powered_by},
    )
    await db.commit()
    return await build_branding_payload(db, settings)


async def _upload_asset(
    kind: str,
    upload: UploadFile,
    request: Request,
    ctx: AuthContext,
    db: AsyncSession,
) -> dict:
    settings = request.app.state.settings
    info = await get_license_info(db, settings)
    _require_white_label(info, f"Custom {kind} upload")
    rules = _ASSET_RULES[kind]
    content_type = (upload.content_type or "").split(";")[0].strip().lower()
    filename_ext = Path(upload.filename or "").suffix.lower()
    extension = rules["extensions"].get(content_type)
    if extension is None:
        # Browsers sometimes send application/octet-stream for .ico files.
        if kind == "favicon" and filename_ext == ".ico" and content_type in {"application/octet-stream", "image/ico"}:
            extension = ".ico"
        elif filename_ext in {".png", ".jpg", ".jpeg", ".webp", ".svg"} and content_type in {"", "application/octet-stream"}:
            mapping = {".png": ".png", ".jpg": ".jpg", ".jpeg": ".jpg", ".webp": ".webp", ".svg": ".svg"}
            extension = mapping[filename_ext]
        else:
            raise AppError("invalid_file_type", f"Unsupported {kind} file type. Upload PNG, JPEG, WebP, or SVG.", status_code=400)
    data = await upload.read(int(rules["max_bytes"]) + 1)
    if len(data) > int(rules["max_bytes"]):
        raise AppError("file_too_large", f"{kind.title()} exceeds the {int(rules['max_bytes']) // 1024} KB limit", status_code=413)
    if not data:
        raise AppError("empty_file", "Uploaded file is empty", status_code=400)
    if extension == ".svg":
        data = _sanitize_svg(data)
    branding_dir = (settings.data_dir / "branding").resolve()
    branding_dir.mkdir(parents=True, exist_ok=True)
    new_filename = f"{kind}-{uuid4().hex}{extension}"
    (branding_dir / new_filename).write_bytes(data)
    config = await get_branding_config(db)
    old_filename = config.get(f"{kind}_file")
    config[f"{kind}_file"] = new_filename
    await SettingRepository(db).set(BRANDING_KEY, config)
    old_path = asset_path(settings, old_filename)
    if old_path is not None and old_path.exists():
        try:
            old_path.unlink()
        except OSError:
            pass
    add_audit(
        db,
        action=f"branding.{kind}_uploaded",
        user_id=ctx.user.id,
        entity_type="settings",
        entity_id="branding",
        ip_address=request.client.host if request.client else None,
        details={"content_type": content_type, "bytes": len(data)},
    )
    await db.commit()
    return await build_branding_payload(db, settings)


@router.post("/settings/branding/logo")
async def upload_logo(
    request: Request,
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await _upload_asset("logo", file, request, ctx, db)


@router.post("/settings/branding/favicon")
async def upload_favicon(
    request: Request,
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await _upload_asset("favicon", file, request, ctx, db)


async def _serve_asset(kind: str, request: Request, db: AsyncSession) -> FileResponse:
    settings = request.app.state.settings
    info = await get_license_info(db, settings)
    if not info.features.get("white_label"):
        raise NotFoundError("Branding asset", kind)
    config = await get_branding_config(db)
    path = asset_path(settings, config.get(f"{kind}_file"))
    if path is None or not path.exists():
        raise NotFoundError("Branding asset", kind)
    media_types = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".svg": "image/svg+xml", ".ico": "image/x-icon"}
    return FileResponse(path, media_type=media_types.get(path.suffix.lower(), "application/octet-stream"), headers={"Cache-Control": "public, max-age=300"})


@router.get("/branding/logo", include_in_schema=False)
async def get_logo_asset(request: Request, db: AsyncSession = Depends(get_db)) -> FileResponse:
    return await _serve_asset("logo", request, db)


@router.get("/branding/favicon", include_in_schema=False)
async def get_favicon_asset(request: Request, db: AsyncSession = Depends(get_db)) -> FileResponse:
    return await _serve_asset("favicon", request, db)
