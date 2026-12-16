from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.branding import DEFAULT_ACCENT, DEFAULT_ACCENT_2, PRODUCT_NAME, PRODUCT_TAGLINE
from apimon.core.config import Settings
from apimon.core.licensing import default_branding, get_license_info
from apimon.db.repositories import SettingRepository

BRANDING_KEY = "branding"
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def normalize_branding(stored: Any) -> dict[str, Any]:
    config = default_branding()
    if isinstance(stored, dict):
        for key in ("product_name", "accent", "accent_2", "logo_file", "favicon_file"):
            if isinstance(stored.get(key), str) and stored[key].strip():
                config[key] = stored[key].strip()
        config["remove_powered_by"] = bool(stored.get("remove_powered_by", False))
    if not _HEX_COLOR.match(str(config.get("accent") or "")):
        config["accent"] = DEFAULT_ACCENT
    if not _HEX_COLOR.match(str(config.get("accent_2") or "")):
        config["accent_2"] = DEFAULT_ACCENT_2
    return config


async def get_branding_config(session: AsyncSession) -> dict[str, Any]:
    stored = await SettingRepository(session).get(BRANDING_KEY, {})
    return normalize_branding(stored)


def asset_path(settings: Settings, filename: str | None) -> Path | None:
    if not filename:
        return None
    safe_name = Path(filename).name
    candidate = (settings.data_dir / "branding" / safe_name).resolve()
    root = (settings.data_dir / "branding").resolve()
    if root not in candidate.parents:
        return None
    return candidate


def asset_urls(settings: Settings, config: dict[str, Any]) -> tuple[str | None, str | None]:
    logo_url = f"/api/v1/branding/logo?v={config['logo_file']}" if config.get("logo_file") else None
    favicon_url = f"/api/v1/branding/favicon?v={config['favicon_file']}" if config.get("favicon_file") else None
    return logo_url, favicon_url


async def build_branding_payload(session: AsyncSession, settings: Settings) -> dict[str, Any]:
    config = await get_branding_config(session)
    info = await get_license_info(session, settings)
    white_label_allowed = bool(info.features.get("white_label"))
    if white_label_allowed:
        logo_url, favicon_url = asset_urls(settings, config)
        product_name = config["product_name"]
        remove_powered_by = bool(config.get("remove_powered_by"))
    else:
        # Without an active white-label feature, fall back to APIMon branding. Accent colors remain available on all plans.
        logo_url, favicon_url = None, None
        product_name = PRODUCT_NAME
        remove_powered_by = False
    powered_by = not (remove_powered_by and white_label_allowed)
    return {
        "product_name": product_name,
        "tagline": PRODUCT_TAGLINE,
        "accent": config["accent"],
        "accent_2": config["accent_2"],
        "logo_url": logo_url,
        "favicon_url": favicon_url,
        "remove_powered_by": remove_powered_by,
        "white_label_allowed": white_label_allowed,
        "powered_by": powered_by,
        "license_status": info.status,
    }


def fallback_branding_payload() -> dict[str, Any]:
    return {
        "product_name": PRODUCT_NAME,
        "tagline": PRODUCT_TAGLINE,
        "accent": DEFAULT_ACCENT,
        "accent_2": DEFAULT_ACCENT_2,
        "logo_url": None,
        "favicon_url": None,
        "remove_powered_by": False,
        "white_label_allowed": False,
        "powered_by": True,
        "license_status": None,
    }
