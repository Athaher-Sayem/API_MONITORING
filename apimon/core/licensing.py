from __future__ import annotations

import base64
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.branding import PRODUCT_NAME
from apimon.core.config import Settings
from apimon.core.errors import AppError
from apimon.core.security.crypto import SecretBox
from apimon.core.time import ensure_utc, isoformat, utcnow
from apimon.db.models import Endpoint, LicenseState, Project, SdkClient

LICENSE_PREFIX = "APIMON1"

PLANS: dict[str, dict[str, Any]] = {
    "starter": {
        "max_projects": 1,
        "max_endpoints": 50,
        "max_sdk_apps": 1,
        "retention_days": 14,
        "features": {"white_label": False, "api_access": False, "sso": False, "priority_support": False},
    },
    "pro": {
        "max_projects": 5,
        "max_endpoints": 500,
        "max_sdk_apps": 5,
        "retention_days": 90,
        "features": {"white_label": True, "api_access": True, "sso": False, "priority_support": False},
    },
    "business": {
        "max_projects": -1,
        "max_endpoints": -1,
        "max_sdk_apps": -1,
        "retention_days": 365,
        "features": {"white_label": True, "api_access": True, "sso": True, "priority_support": True},
    },
}


class LicenseError(AppError):
    def __init__(self, message: str) -> None:
        super().__init__("invalid_license", message, status_code=422)


@dataclass
class LicenseInfo:
    status: str
    plan: str
    customer_name: str | None
    customer_email: str | None
    limits: dict[str, int]
    features: dict[str, bool]
    trial_days_remaining: int | None
    trial_ends_at: datetime | None
    issued_at: str | None
    support_expires_at: str | None
    license_id: str | None
    public_key_configured: bool
    usage: dict[str, int] = field(default_factory=dict)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def public_key_to_string(public_key: Ed25519PublicKey) -> str:
    raw = public_key.public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii")


def load_public_key(value: str) -> Ed25519PublicKey:
    text = value.strip()
    if text.startswith("-----BEGIN"):
        loaded = serialization.load_pem_public_key(text.encode("ascii"))
        if not isinstance(loaded, Ed25519PublicKey):
            raise ValueError("License public key must be Ed25519")
        return loaded
    raw = base64.b64decode(text + "=" * (-len(text) % 4))
    if len(raw) != 32:
        raise ValueError("Ed25519 public key must be 32 bytes")
    return Ed25519PublicKey.from_public_bytes(raw)


def canonical_payload(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def make_license_key(payload: dict[str, Any], private_key: Ed25519PrivateKey) -> str:
    encoded = canonical_payload(payload)
    signature = private_key.sign(encoded)
    return f"{LICENSE_PREFIX}.{_b64url_encode(encoded)}.{_b64url_encode(signature)}"


def verify_license_key(key_text: str, public_key_value: str | None) -> dict[str, Any]:
    if not public_key_value:
        raise LicenseError("This server has no license public key configured (APIMON_LICENSE_PUBLIC_KEY)")
    parts = "".join(str(key_text).split()).split(".")
    if len(parts) != 3 or parts[0] != LICENSE_PREFIX:
        raise LicenseError("License key format is invalid")
    try:
        payload_bytes = _b64url_decode(parts[1])
        signature = _b64url_decode(parts[2])
        public_key = load_public_key(public_key_value)
        public_key.verify(signature, payload_bytes)
    except (InvalidSignature, ValueError, Exception) as exc:
        raise LicenseError("License signature is invalid for this server") from exc
    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception as exc:
        raise LicenseError("License payload is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise LicenseError("License payload is invalid")
    if payload.get("plan") not in PLANS:
        raise LicenseError("License plan is not recognized")
    for field_name in ("max_projects", "max_endpoints", "max_sdk_apps", "retention_days"):
        value = payload.get(field_name)
        if not isinstance(value, int) or isinstance(value, bool) or value == 0 or value < -1:
            raise LicenseError(f"License field {field_name} is invalid")
    if not isinstance(payload.get("features"), dict):
        raise LicenseError("License features are invalid")
    return payload


def _limits_from_payload(payload: dict[str, Any]) -> tuple[dict[str, int], dict[str, bool]]:
    plan = str(payload["plan"])
    defaults = PLANS[plan]
    limits = {
        "max_projects": int(payload.get("max_projects", defaults["max_projects"])),
        "max_endpoints": int(payload.get("max_endpoints", defaults["max_endpoints"])),
        "max_sdk_apps": int(payload.get("max_sdk_apps", defaults["max_sdk_apps"])),
        "retention_days": int(payload.get("retention_days", defaults["retention_days"])),
    }
    features = {key: bool((payload.get("features") or {}).get(key, default)) for key, default in defaults["features"].items()}
    return limits, features


async def usage_counts(session: AsyncSession) -> dict[str, int]:
    projects = int(
        (await session.execute(select(func.count()).select_from(Project).where(Project.deleted_at.is_(None)))).scalar_one()
    )
    endpoints = int(
        (await session.execute(select(func.count()).select_from(Endpoint).where(Endpoint.deleted_at.is_(None)))).scalar_one()
    )
    sdk_apps = int((await session.execute(select(func.count()).select_from(SdkClient))).scalar_one())
    return {"projects": projects, "endpoints": endpoints, "sdk_apps": sdk_apps}


async def get_license_info(session: AsyncSession, settings: Settings, *, now: datetime | None = None) -> LicenseInfo:
    now = ensure_utc(now) or utcnow()
    state = await session.get(LicenseState, 1)
    if state is None:
        state = LicenseState(id=1, status="trial", trial_started_at=now)
        session.add(state)
        await session.flush()
    trial_ends_at = (ensure_utc(state.trial_started_at) or now) + timedelta(days=settings.trial_days)
    trial_days_remaining = max(0, int(math.ceil((trial_ends_at - now).total_seconds() / 86400.0)))
    usage = await usage_counts(session)
    public_configured = bool(settings.license_public_key)

    if state.key_text_encrypted:
        if not public_configured:
            return LicenseInfo(
                status="invalid",
                plan="none",
                customer_name=None,
                customer_email=None,
                limits={"max_projects": 0, "max_endpoints": 0, "max_sdk_apps": 0, "retention_days": 0},
                features={key: False for key in PLANS["starter"]["features"]},
                trial_days_remaining=0,
                trial_ends_at=trial_ends_at,
                issued_at=None,
                support_expires_at=None,
                license_id=None,
                public_key_configured=False,
                usage=usage,
            )
        last_verified = ensure_utc(state.last_verified_at)
        if last_verified is not None and now < last_verified - timedelta(minutes=5):
            # Clock rollback farther than tolerance invalidates the stored license.
            return LicenseInfo(
                status="invalid",
                plan="none",
                customer_name=None,
                customer_email=None,
                limits={"max_projects": 0, "max_endpoints": 0, "max_sdk_apps": 0, "retention_days": 0},
                features={key: False for key in PLANS["starter"]["features"]},
                trial_days_remaining=0,
                trial_ends_at=trial_ends_at,
                issued_at=None,
                support_expires_at=None,
                license_id=None,
                public_key_configured=True,
                usage=usage,
            )
        try:
            box = SecretBox.from_settings(settings)
            key_text = box.decrypt(state.key_text_encrypted) or ""
            payload = verify_license_key(key_text, settings.license_public_key)
            limits, features = _limits_from_payload(payload)
            state.payload = payload
            state.status = "active"
            state.last_verified_at = now
            await session.flush()
            return LicenseInfo(
                status="active",
                plan=str(payload["plan"]),
                customer_name=payload.get("customer_name"),
                customer_email=payload.get("customer_email"),
                limits=limits,
                features=features,
                trial_days_remaining=None,
                trial_ends_at=trial_ends_at,
                issued_at=payload.get("issued_at"),
                support_expires_at=payload.get("support_expires_at"),
                license_id=payload.get("license_id"),
                public_key_configured=True,
                usage=usage,
            )
        except Exception:
            state.status = "invalid"
            await session.flush()
            return LicenseInfo(
                status="invalid",
                plan="none",
                customer_name=None,
                customer_email=None,
                limits={"max_projects": 0, "max_endpoints": 0, "max_sdk_apps": 0, "retention_days": 0},
                features={key: False for key in PLANS["starter"]["features"]},
                trial_days_remaining=0,
                trial_ends_at=trial_ends_at,
                issued_at=None,
                support_expires_at=None,
                license_id=None,
                public_key_configured=True,
                usage=usage,
            )

    starter = PLANS["starter"]
    status = "expired" if now > trial_ends_at else "trial"
    state.status = status
    state.last_verified_at = now
    await session.flush()
    return LicenseInfo(
        status=status,
        plan="trial",
        customer_name=None,
        customer_email=None,
        limits={
            "max_projects": int(starter["max_projects"]),
            "max_endpoints": int(starter["max_endpoints"]),
            "max_sdk_apps": int(starter["max_sdk_apps"]),
            "retention_days": int(starter["retention_days"]),
        },
        features={key: bool(value) for key, value in starter["features"].items()},
        trial_days_remaining=trial_days_remaining,
        trial_ends_at=trial_ends_at,
        issued_at=None,
        support_expires_at=None,
        license_id=None,
        public_key_configured=public_configured,
        usage=usage,
    )


async def install_license_key(session: AsyncSession, settings: Settings, key_text: str, box: SecretBox) -> LicenseInfo:
    if not settings.license_public_key:
        raise AppError(
            "license_key_unavailable",
            "Set APIMON_LICENSE_PUBLIC_KEY on this server before installing a license key.",
            status_code=422,
        )
    cleaned = "".join(str(key_text or "").split())
    if not cleaned:
        raise AppError("invalid_license", "Paste a license key to install", status_code=422)
    payload = verify_license_key(cleaned, settings.license_public_key)
    state = await session.get(LicenseState, 1)
    if state is None:
        state = LicenseState(id=1, status="trial", trial_started_at=utcnow())
        session.add(state)
    now = utcnow()
    state.key_text_encrypted = box.encrypt(cleaned)
    state.payload = payload
    state.status = "active"
    state.installed_at = now
    state.last_verified_at = now
    await session.flush()
    return await get_license_info(session, settings, now=now)


def serialize_license_info(info: LicenseInfo) -> dict[str, Any]:
    return {
        "status": info.status,
        "plan": info.plan,
        "customer_name": info.customer_name,
        "customer_email": info.customer_email,
        "trial_days_remaining": info.trial_days_remaining,
        "trial_ends_at": isoformat(info.trial_ends_at),
        "issued_at": info.issued_at,
        "support_expires_at": info.support_expires_at,
        "limits": info.limits,
        "usage": info.usage,
        "features": info.features,
        "license_id": info.license_id,
        "public_key_configured": info.public_key_configured,
    }


RESOURCE_TO_LIMIT = {
    "projects": ("max_projects", "projects"),
    "endpoints": ("max_endpoints", "endpoints"),
    "sdk_apps": ("max_sdk_apps", "sdk_apps"),
}


async def enforce_limit(
    session: AsyncSession,
    settings: Settings,
    resource: str,
    *,
    additional: int = 1,
) -> LicenseInfo | None:
    """Raise a friendly 402 before adding a resource that exceeds the license limits.

    Existing data and monitoring are never removed or paused by this check.
    test_mode bypasses limits so the automated test-suite can create fixtures freely.
    """
    if settings.test_mode or additional <= 0:
        return None
    key_name, usage_key = RESOURCE_TO_LIMIT[resource]
    info = await get_license_info(session, settings)
    if info.status in {"expired", "invalid"}:
        message = (
            "Your 14-day trial has ended. Existing endpoints and monitoring continue unaffected — install a license to add new projects, endpoints, or SDK apps."
            if info.status == "expired"
            else "The installed license is invalid on this server. Existing endpoints and monitoring continue unaffected — install a valid license to add new resources."
        )
        raise AppError(
            "license_required",
            message,
            status_code=402,
            details={"resource": resource, "status": info.status, "plan": info.plan},
        )
    limit = info.limits.get(key_name, 0)
    if limit < 0:
        return info
    used = info.usage.get(usage_key, 0)
    if used + additional > limit:
        label = resource.replace("_", " ")
        raise AppError(
            "license_limit_reached",
            f"Your {info.plan} plan allows {limit} {label}. Existing endpoints and monitoring continue unaffected — upgrade your license to add more.",
            status_code=402,
            details={"resource": resource, "used": used, "limit": limit, "plan": info.plan},
        )
    return info


async def effective_retention_policy(
    session: AsyncSession, settings: Settings, policy: dict[str, Any]
) -> dict[str, Any]:
    if settings.test_mode:
        return policy
    info = await get_license_info(session, settings)
    licensed_days = int(info.limits.get("retention_days", 0) or 0)
    if info.status in {"trial", "active"} and licensed_days > 0:
        return {
            **policy,
            "raw_days": min(int(policy.get("raw_days", 14)), licensed_days),
            "rollup_1m_days": min(int(policy.get("rollup_1m_days", 30)), licensed_days),
        }
    return policy


def default_branding() -> dict[str, Any]:
    return {
        "product_name": PRODUCT_NAME,
        "accent": "#6366F1",
        "accent_2": "#8B5CF6",
        "remove_powered_by": False,
        "logo_file": None,
        "favicon_file": None,
    }
