from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.alerts.channels.registry import get_channel
from apimon.alerts.rules import (
    SCOPE_TYPES,
    decrypt_channel_config,
    encrypt_channel_config,
    get_hygiene,
    serialize_channel,
    serialize_delivery,
    serialize_rule,
    set_hygiene,
)
from apimon.core.auth import add_audit
from apimon.core.errors import AppError, NotFoundError
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.core.time import utcnow
from apimon.db.enums import Role
from apimon.db.models import AlertChannel, AlertDelivery, AlertRule, Endpoint, Group, Service
from apimon.scanner.service import get_project_or_404

router = APIRouter(prefix="/api/v1", tags=["alerts"])


class RuleCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    rule_type: Literal["down", "recovered", "latency", "error_rate", "status_5xx_spike", "ssl_expiring", "sdk_no_data"]
    severity: Literal["info", "warning", "critical"] = "critical"
    scope_type: Literal["project", "service", "group", "endpoint"] = "project"
    scope_id: UUID | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    channel_ids: list[str] = Field(default_factory=list)
    is_enabled: bool = True


class RuleUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    rule_type: Literal["down", "recovered", "latency", "error_rate", "status_5xx_spike", "ssl_expiring", "sdk_no_data"] | None = None
    severity: Literal["info", "warning", "critical"] | None = None
    scope_type: Literal["project", "service", "group", "endpoint"] | None = None
    scope_id: UUID | None = None
    params: dict[str, Any] | None = None
    channel_ids: list[str] | None = None
    is_enabled: bool | None = None


class ChannelCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    channel_type: Literal["email", "webhook"]
    config: dict[str, Any] = Field(default_factory=dict)
    is_enabled: bool = True


class ChannelUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    config: dict[str, Any] | None = None
    is_enabled: bool | None = None


class HygieneUpdateRequest(BaseModel):
    quiet_hours_enabled: bool | None = None
    quiet_hours_start: str | None = None
    quiet_hours_end: str | None = None
    timezone: str | None = None
    cooldown_minutes: int | None = Field(default=None, ge=0, le=1440)
    escalate_after_minutes: int | None = Field(default=None, ge=0, le=10080)


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def _validate_scope(db: AsyncSession, project_id: UUID, scope_type: str, scope_id: UUID | None) -> UUID | None:
    if scope_type not in SCOPE_TYPES:
        raise AppError("invalid_scope", "Unsupported rule scope", status_code=422)
    if scope_type == "project":
        if scope_id is not None and scope_id != project_id:
            raise AppError("invalid_scope", "Project-scoped rules cannot target another project", status_code=422)
        return None
    if scope_id is None:
        raise AppError("invalid_scope", "scope_id is required for service, group, or endpoint rules", status_code=422)
    if scope_type == "service":
        service = await db.get(Service, scope_id)
        valid = service is not None and service.deleted_at is None and service.project_id == project_id
    elif scope_type == "group":
        group = await db.get(Group, scope_id)
        if group is None or group.deleted_at is not None:
            valid = False
        else:
            service = await db.get(Service, group.service_id)
            valid = service is not None and service.project_id == project_id
    else:
        endpoint = await db.get(Endpoint, scope_id)
        valid = endpoint is not None and endpoint.deleted_at is None and endpoint.project_id == project_id
    if not valid:
        raise AppError("invalid_scope", "Scope does not exist in this project", status_code=422)
    return scope_id


async def _validate_channel_ids(db: AsyncSession, project_id: UUID, channel_ids: list[str]) -> list[str]:
    normalized: list[str] = []
    for raw in channel_ids:
        try:
            channel_id = UUID(str(raw))
        except ValueError as exc:
            raise AppError("invalid_channel", "Channel IDs must be valid UUIDs", status_code=422) from exc
        channel = await db.get(AlertChannel, channel_id)
        if channel is None or channel.project_id != project_id:
            raise AppError("invalid_channel", "Alert channel does not belong to this project", status_code=422)
        normalized.append(str(channel_id))
    return list(dict.fromkeys(normalized))


def _validate_params(params: dict[str, Any]) -> dict[str, Any]:
    for key in ("cooldown_minutes", "escalate_after_minutes", "threshold_ms", "seconds"):
        if key in params and params[key] is not None:
            try:
                if float(params[key]) < 0:
                    raise AppError("invalid_params", f"{key} cannot be negative", status_code=422)
            except (TypeError, ValueError) as exc:
                raise AppError("invalid_params", f"{key} must be a number", status_code=422) from exc
    for key in ("consecutive_failures", "failure_threshold", "consecutive_successes", "recovery_threshold", "window_minutes", "min_samples", "threshold_count", "group_threshold", "group_window_seconds", "days_before"):
        if key in params and params[key] is not None:
            try:
                if int(params[key]) < 1:
                    raise AppError("invalid_params", f"{key} must be at least 1", status_code=422)
            except (TypeError, ValueError) as exc:
                raise AppError("invalid_params", f"{key} must be an integer", status_code=422) from exc
    return params


async def _load_rule(db: AsyncSession, rule_id: UUID) -> AlertRule:
    rule = await db.get(AlertRule, rule_id)
    if rule is None:
        raise NotFoundError("Alert rule", rule_id)
    return rule


async def _load_channel(db: AsyncSession, channel_id: UUID) -> AlertChannel:
    channel = await db.get(AlertChannel, channel_id)
    if channel is None:
        raise NotFoundError("Alert channel", channel_id)
    return channel


async def _load_delivery(db: AsyncSession, delivery_id: UUID) -> AlertDelivery:
    delivery = await db.get(AlertDelivery, delivery_id)
    if delivery is None:
        raise NotFoundError("Alert delivery", delivery_id)
    return delivery


# --------------------------------------------------------------------------- rules

@router.get("/projects/{project_id}/alert-rules")
async def list_rules(
    project_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    rows = (
        await db.execute(
            select(AlertRule).where(AlertRule.project_id == project_id).order_by(AlertRule.created_at.asc())
        )
    ).scalars().all()
    return {"items": [serialize_rule(rule) for rule in rows]}


@router.post("/projects/{project_id}/alert-rules", status_code=201)
async def create_rule(
    project_id: UUID,
    payload: RuleCreateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    scope_id = await _validate_scope(db, project_id, payload.scope_type, payload.scope_id)
    channel_ids = await _validate_channel_ids(db, project_id, payload.channel_ids)
    rule = AlertRule(
        project_id=project_id,
        name=payload.name.strip(),
        rule_type=payload.rule_type,
        severity=payload.severity,
        scope_type=payload.scope_type,
        scope_id=scope_id,
        params=_validate_params(dict(payload.params)),
        channel_ids=channel_ids,
        is_enabled=payload.is_enabled,
    )
    db.add(rule)
    await db.flush()
    add_audit(db, action="alert_rule.created", user_id=ctx.user.id, entity_type="alert_rule", entity_id=rule.id, ip_address=_ip(request))
    await db.commit()
    return serialize_rule(rule)


@router.get("/alert-rules/{rule_id}")
async def get_rule(
    rule_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return serialize_rule(await _load_rule(db, rule_id))


@router.patch("/alert-rules/{rule_id}")
async def update_rule(
    rule_id: UUID,
    payload: RuleUpdateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    rule = await _load_rule(db, rule_id)
    data = payload.model_dump(exclude_unset=True)
    if "scope_type" in data or "scope_id" in data:
        scope_type = data.get("scope_type") or rule.scope_type
        scope_id = data.get("scope_id", rule.scope_id)
        if scope_type == "project":
            scope_id = None
        rule.scope_type = scope_type
        rule.scope_id = await _validate_scope(db, rule.project_id, scope_type, scope_id)
    if "channel_ids" in data and data["channel_ids"] is not None:
        rule.channel_ids = await _validate_channel_ids(db, rule.project_id, data["channel_ids"])
    if "name" in data and data["name"] is not None:
        rule.name = data["name"].strip()
    if "rule_type" in data and data["rule_type"] is not None:
        rule.rule_type = data["rule_type"]
    if "severity" in data and data["severity"] is not None:
        rule.severity = data["severity"]
    if "params" in data and data["params"] is not None:
        rule.params = _validate_params(dict(data["params"]))
    if "is_enabled" in data and data["is_enabled"] is not None:
        rule.is_enabled = data["is_enabled"]
    rule.updated_at = utcnow()
    add_audit(db, action="alert_rule.updated", user_id=ctx.user.id, entity_type="alert_rule", entity_id=rule.id, ip_address=_ip(request))
    await db.commit()
    return serialize_rule(rule)


@router.delete("/alert-rules/{rule_id}", status_code=204)
async def delete_rule(
    rule_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    rule = await _load_rule(db, rule_id)
    add_audit(db, action="alert_rule.deleted", user_id=ctx.user.id, entity_type="alert_rule", entity_id=rule.id, ip_address=_ip(request))
    await db.delete(rule)
    await db.commit()
    return Response(status_code=204)


# --------------------------------------------------------------------------- channels

@router.get("/projects/{project_id}/alert-channels")
async def list_channels(
    project_id: UUID,
    request: Request,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    rows = (
        await db.execute(
            select(AlertChannel).where(AlertChannel.project_id == project_id).order_by(AlertChannel.created_at.asc())
        )
    ).scalars().all()
    box = request.app.state.secret_box
    return {"items": [serialize_channel(channel, box) for channel in rows]}


@router.post("/projects/{project_id}/alert-channels", status_code=201)
async def create_channel(
    project_id: UUID,
    payload: ChannelCreateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    box = request.app.state.secret_box
    encrypted = await encrypt_channel_config(box, payload.channel_type, payload.config)
    channel = AlertChannel(
        project_id=project_id,
        name=payload.name.strip(),
        channel_type=payload.channel_type,
        config_encrypted=encrypted,
        is_enabled=payload.is_enabled,
    )
    db.add(channel)
    await db.flush()
    add_audit(db, action="alert_channel.created", user_id=ctx.user.id, entity_type="alert_channel", entity_id=channel.id, ip_address=_ip(request), details={"type": channel.channel_type})
    await db.commit()
    return serialize_channel(channel, box)


@router.get("/alert-channels/{channel_id}")
async def get_channel_endpoint(
    channel_id: UUID,
    request: Request,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    channel = await _load_channel(db, channel_id)
    return serialize_channel(channel, request.app.state.secret_box)


@router.patch("/alert-channels/{channel_id}")
async def update_channel(
    channel_id: UUID,
    payload: ChannelUpdateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    channel = await _load_channel(db, channel_id)
    box = request.app.state.secret_box
    data = payload.model_dump(exclude_unset=True)
    if "config" in data and data["config"] is not None:
        channel.config_encrypted = await encrypt_channel_config(
            box, channel.channel_type, data["config"], existing_encrypted=channel.config_encrypted
        )
    if "name" in data and data["name"] is not None:
        channel.name = data["name"].strip()
    if "is_enabled" in data and data["is_enabled"] is not None:
        channel.is_enabled = data["is_enabled"]
    channel.updated_at = utcnow()
    add_audit(db, action="alert_channel.updated", user_id=ctx.user.id, entity_type="alert_channel", entity_id=channel.id, ip_address=_ip(request))
    await db.commit()
    return serialize_channel(channel, box)


@router.delete("/alert-channels/{channel_id}", status_code=204)
async def delete_channel(
    channel_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    channel = await _load_channel(db, channel_id)
    # Disable instead of deleting to keep delivery history intact.
    channel.is_enabled = False
    channel.updated_at = utcnow()
    add_audit(db, action="alert_channel.disabled", user_id=ctx.user.id, entity_type="alert_channel", entity_id=channel.id, ip_address=_ip(request))
    await db.commit()
    return Response(status_code=204)


@router.post("/alert-channels/{channel_id}/test")
async def test_channel(
    channel_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    channel = await _load_channel(db, channel_id)
    settings = request.app.state.settings
    box = request.app.state.secret_box
    config = decrypt_channel_config(box, channel)
    plugin = get_channel(channel.channel_type)
    result = await plugin.send_test(config, settings, box)
    add_audit(
        db,
        action="alert_channel.tested",
        user_id=ctx.user.id,
        entity_type="alert_channel",
        entity_id=channel.id,
        ip_address=_ip(request),
        details={"success": result.success},
    )
    await db.commit()
    return {"success": result.success, "response_status": result.response_status, "error": result.error}


# --------------------------------------------------------------------------- deliveries & hygiene

@router.get("/projects/{project_id}/alert-deliveries")
async def list_deliveries(
    project_id: UUID,
    status: str | None = Query(default=None, pattern="^(pending|retrying|sent|failed)$"),
    channel_id: UUID | None = None,
    event_type: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    conditions = [AlertChannel.project_id == project_id]
    if status:
        conditions.append(AlertDelivery.status == status)
    if channel_id:
        conditions.append(AlertDelivery.channel_id == channel_id)
    if event_type:
        conditions.append(AlertDelivery.event_type == event_type)
    base = select(AlertDelivery, AlertChannel.name, AlertChannel.channel_type).join(
        AlertChannel, AlertChannel.id == AlertDelivery.channel_id
    ).where(*conditions)
    total = int((await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one())
    rows = (
        await db.execute(base.order_by(AlertDelivery.created_at.desc()).limit(page_size).offset((page - 1) * page_size))
    ).all()
    items = []
    for delivery, channel_name, channel_type in rows:
        item = serialize_delivery(delivery)
        item["channel_name"] = channel_name
        item["channel_type"] = channel_type
        items.append(item)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("/alert-deliveries/{delivery_id}/retry")
async def retry_delivery(
    delivery_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    delivery = await _load_delivery(db, delivery_id)
    if delivery.status == "sent":
        raise AppError("already_sent", "This delivery has already been sent", status_code=409)
    delivery.status = "pending"
    delivery.attempts = 0
    delivery.last_error = None
    delivery.next_attempt_at = utcnow()
    add_audit(db, action="alert_delivery.retried", user_id=ctx.user.id, entity_type="alert_delivery", entity_id=delivery.id, ip_address=_ip(request))
    await db.commit()
    return serialize_delivery(delivery)


@router.get("/projects/{project_id}/alert-hygiene")
async def get_alert_hygiene(
    project_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    return await get_hygiene(db, project_id)


@router.put("/projects/{project_id}/alert-hygiene")
async def update_alert_hygiene(
    project_id: UUID,
    payload: HygieneUpdateRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    current = await get_hygiene(db, project_id)
    updates = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
    merged = await set_hygiene(db, project_id, {**current, **updates})
    add_audit(db, action="alert_hygiene.updated", user_id=ctx.user.id, entity_type="project", entity_id=project_id, ip_address=_ip(request))
    await db.commit()
    return merged
