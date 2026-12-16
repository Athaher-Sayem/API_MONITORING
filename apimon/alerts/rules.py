from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.config import Settings
from apimon.core.errors import AppError
from apimon.core.security.crypto import SecretBox
from apimon.core.time import ensure_utc, isoformat, utcnow
from apimon.db.models import (
    AlertChannel,
    AlertDelivery,
    AlertRule,
    CheckResult,
    Endpoint,
    Incident,
    Project,
)
from apimon.db.repositories import SettingRepository
from apimon.incidents.maintenance import endpoint_maintenance_state
from apimon.monitor.runner import CheckOutcome

RULE_TYPES = {
    "down",
    "recovered",
    "latency",
    "error_rate",
    "status_5xx_spike",
    "ssl_expiring",
    "sdk_no_data",
}
SCOPE_TYPES = {"project", "service", "group", "endpoint"}
SEVERITIES = {"info", "warning", "critical"}
CHANNEL_TYPES = {"email", "webhook"}

DEFAULT_HYGIENE: dict[str, Any] = {
    "quiet_hours_enabled": False,
    "quiet_hours_start": "22:00",
    "quiet_hours_end": "07:00",
    "timezone": "UTC",
    "cooldown_minutes": 15,
    "escalate_after_minutes": 0,
}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# --------------------------------------------------------------------------- channel configs

def decrypt_channel_config(box: SecretBox, channel: AlertChannel) -> dict[str, Any]:
    plaintext = box.decrypt(channel.config_encrypted) or "{}"
    try:
        parsed = json.loads(plaintext)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


async def encrypt_channel_config(
    box: SecretBox,
    channel_type: str,
    config: dict[str, Any] | None,
    existing_encrypted: str | None = None,
) -> str:
    if channel_type not in CHANNEL_TYPES:
        raise AppError("invalid_channel_type", "Channel type must be email or webhook", status_code=422)
    incoming = dict(config or {})
    existing: dict[str, Any] = {}
    if existing_encrypted:
        try:
            existing = json.loads(box.decrypt(existing_encrypted) or "{}")
        except Exception:
            existing = {}
    if channel_type == "email":
        normalized = _validate_email_config(incoming, existing)
    else:
        normalized = _validate_webhook_config(incoming, existing)
    return box.encrypt(json.dumps(normalized)) or ""


def _validate_email_config(config: dict[str, Any], existing: dict[str, Any]) -> dict[str, Any]:
    host = str(config.get("host") or "").strip()
    if not host:
        raise AppError("invalid_channel_config", "SMTP host is required", status_code=422)
    try:
        port = int(config.get("port") or 587)
    except (TypeError, ValueError) as exc:
        raise AppError("invalid_channel_config", "SMTP port must be a number", status_code=422) from exc
    if not 1 <= port <= 65535:
        raise AppError("invalid_channel_config", "SMTP port is out of range", status_code=422)
    from_address = str(config.get("from_address") or "").strip()
    if not _EMAIL_RE.match(from_address):
        raise AppError("invalid_channel_config", "A valid from address is required", status_code=422)
    raw_recipients = config.get("to_addresses")
    if isinstance(raw_recipients, str):
        raw_recipients = [part.strip() for part in raw_recipients.split(",") if part.strip()]
    if not isinstance(raw_recipients, list) or not raw_recipients:
        raise AppError("invalid_channel_config", "At least one recipient is required", status_code=422)
    recipients = [str(item).strip() for item in raw_recipients if str(item).strip()]
    if not recipients or any(not _EMAIL_RE.match(item) for item in recipients):
        raise AppError("invalid_channel_config", "All recipient addresses must be valid emails", status_code=422)
    tls_mode = str(config.get("tls_mode") or "starttls").lower()
    if tls_mode not in {"ssl", "starttls", "none"}:
        raise AppError("invalid_channel_config", "TLS mode must be ssl, starttls, or none", status_code=422)
    password = config.get("password")
    if password is None or password == "":
        password = existing.get("password", "")
    password = str(password or "")
    return {
        "host": host,
        "port": port,
        "username": str(config.get("username") or "").strip(),
        "password": password,
        "tls_mode": tls_mode,
        "from_address": from_address,
        "to_addresses": recipients,
        "timeout_s": float(config.get("timeout_s") or 10.0),
    }


def _validate_webhook_config(config: dict[str, Any], existing: dict[str, Any]) -> dict[str, Any]:
    url = str(config.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise AppError("invalid_channel_config", "Webhook URL must start with http:// or https://", status_code=422)
    method = str(config.get("method") or "POST").upper()
    if method not in {"POST", "PUT", "PATCH"}:
        raise AppError("invalid_channel_config", "Webhook method must be POST, PUT, or PATCH", status_code=422)
    headers = config.get("headers")
    if headers is None:
        headers = existing.get("headers", {})
    if not isinstance(headers, dict):
        raise AppError("invalid_channel_config", "Webhook headers must be an object", status_code=422)
    clean_headers = {str(k): str(v) for k, v in headers.items() if str(k).strip()}
    template = config.get("payload_template", existing.get("payload_template"))
    if template is not None and not isinstance(template, str):
        raise AppError("invalid_channel_config", "Payload template must be a string", status_code=422)
    secret = config.get("hmac_secret")
    if secret is None or secret == "":
        secret = existing.get("hmac_secret", "")
    try:
        max_attempts = int(config.get("max_attempts", existing.get("max_attempts", 3)))
        backoff_seconds = float(config.get("backoff_seconds", existing.get("backoff_seconds", 30)))
        timeout_s = float(config.get("timeout_s", existing.get("timeout_s", 10)))
    except (TypeError, ValueError) as exc:
        raise AppError("invalid_channel_config", "Retry and timeout settings must be numbers", status_code=422) from exc
    if not 1 <= max_attempts <= 10:
        raise AppError("invalid_channel_config", "max_attempts must be between 1 and 10", status_code=422)
    if not 0.1 <= backoff_seconds <= 3600:
        raise AppError("invalid_channel_config", "backoff_seconds must be between 0.1 and 3600", status_code=422)
    if not 0.5 <= timeout_s <= 60:
        raise AppError("invalid_channel_config", "timeout_s must be between 0.5 and 60", status_code=422)
    return {
        "url": url,
        "method": method,
        "headers": clean_headers,
        "payload_template": template,
        "hmac_secret": str(secret or ""),
        "max_attempts": max_attempts,
        "backoff_seconds": backoff_seconds,
        "timeout_s": timeout_s,
    }


def mask_channel_config(channel_type: str, config: dict[str, Any]) -> dict[str, Any]:
    if channel_type == "email":
        return {
            "host": config.get("host"),
            "port": config.get("port"),
            "username": config.get("username"),
            "tls_mode": config.get("tls_mode"),
            "from_address": config.get("from_address"),
            "to_addresses": config.get("to_addresses", []),
            "password_configured": bool(config.get("password")),
            "timeout_s": config.get("timeout_s", 10),
        }
    return {
        "url": config.get("url"),
        "method": config.get("method", "POST"),
        "header_names": sorted((config.get("headers") or {}).keys()),
        "payload_template": config.get("payload_template"),
        "hmac_configured": bool(config.get("hmac_secret")),
        "max_attempts": config.get("max_attempts", 3),
        "backoff_seconds": config.get("backoff_seconds", 30),
        "timeout_s": config.get("timeout_s", 10),
    }


def serialize_channel(channel: AlertChannel, box: SecretBox) -> dict[str, Any]:
    config = decrypt_channel_config(box, channel)
    return {
        "id": str(channel.id),
        "project_id": str(channel.project_id),
        "name": channel.name,
        "channel_type": channel.channel_type,
        "is_enabled": channel.is_enabled,
        "config": mask_channel_config(channel.channel_type, config),
        "created_at": isoformat(channel.created_at),
        "updated_at": isoformat(channel.updated_at),
    }


def serialize_rule(rule: AlertRule) -> dict[str, Any]:
    return {
        "id": str(rule.id),
        "project_id": str(rule.project_id),
        "name": rule.name,
        "rule_type": rule.rule_type,
        "severity": rule.severity,
        "scope_type": rule.scope_type,
        "scope_id": str(rule.scope_id) if rule.scope_id else None,
        "params": rule.params or {},
        "channel_ids": list(rule.channel_ids or []),
        "is_enabled": rule.is_enabled,
        "created_at": isoformat(rule.created_at),
        "updated_at": isoformat(rule.updated_at),
    }


def serialize_delivery(delivery: AlertDelivery) -> dict[str, Any]:
    return {
        "id": str(delivery.id),
        "rule_id": str(delivery.rule_id) if delivery.rule_id else None,
        "incident_id": str(delivery.incident_id) if delivery.incident_id else None,
        "endpoint_id": str(delivery.endpoint_id) if delivery.endpoint_id else None,
        "channel_id": str(delivery.channel_id),
        "event_type": delivery.event_type,
        "severity": delivery.severity,
        "status": delivery.status,
        "attempts": delivery.attempts,
        "last_error": delivery.last_error,
        "payload": delivery.payload,
        "response_status": delivery.response_status,
        "next_attempt_at": isoformat(delivery.next_attempt_at),
        "sent_at": isoformat(delivery.sent_at),
        "created_at": isoformat(delivery.created_at),
    }


# --------------------------------------------------------------------------- hygiene

def _hygiene_key(project_id: UUID) -> str:
    return f"alert_hygiene:{project_id}"


async def get_hygiene(session: AsyncSession, project_id: UUID) -> dict[str, Any]:
    stored = await SettingRepository(session).get(_hygiene_key(project_id), {})
    return {**DEFAULT_HYGIENE, **(stored if isinstance(stored, dict) else {})}


async def set_hygiene(session: AsyncSession, project_id: UUID, values: dict[str, Any]) -> dict[str, Any]:
    merged = {**DEFAULT_HYGIENE, **values}
    for time_key in ("quiet_hours_start", "quiet_hours_end"):
        value = str(merged.get(time_key) or "00:00")
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", value):
            raise AppError("invalid_quiet_hours", "Quiet hours must use HH:MM (24-hour) format", status_code=422)
        merged[time_key] = value
    try:
        ZoneInfo(str(merged.get("timezone") or "UTC"))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise AppError("invalid_timezone", "Unknown timezone", status_code=422) from exc
    if int(merged.get("cooldown_minutes", 15)) < 0 or int(merged.get("escalate_after_minutes", 0)) < 0:
        raise AppError("invalid_hygiene", "Cooldown and escalation minutes cannot be negative", status_code=422)
    await SettingRepository(session).set(_hygiene_key(project_id), merged)
    return merged


def _minutes(value: str) -> int:
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


def in_quiet_hours(hygiene: dict[str, Any], at: datetime) -> bool:
    if not hygiene.get("quiet_hours_enabled"):
        return False
    at = ensure_utc(at) or utcnow()
    try:
        tz = ZoneInfo(str(hygiene.get("timezone") or "UTC"))
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    local = at.astimezone(tz)
    current = local.hour * 60 + local.minute
    start = _minutes(str(hygiene.get("quiet_hours_start") or "22:00"))
    end = _minutes(str(hygiene.get("quiet_hours_end") or "07:00"))
    if start == end:
        return False
    if start < end:
        return start <= current < end
    return current >= start or current < end


# --------------------------------------------------------------------------- matching & enqueue

def rule_matches_endpoint(rule: AlertRule, endpoint: Endpoint) -> bool:
    scope_type = rule.scope_type or "project"
    if scope_type == "project":
        return rule.scope_id is None or rule.scope_id == endpoint.project_id
    if rule.scope_id is None:
        return False
    if scope_type == "service":
        return rule.scope_id == endpoint.service_id
    if scope_type == "group":
        return endpoint.group_id is not None and rule.scope_id == endpoint.group_id
    if scope_type == "endpoint":
        return rule.scope_id == endpoint.id
    return False


async def matching_rules(
    session: AsyncSession, project_id: UUID, rule_type: str, endpoint: Endpoint
) -> list[AlertRule]:
    rows = (
        await session.execute(
            select(AlertRule).where(
                AlertRule.project_id == project_id,
                AlertRule.rule_type == rule_type,
                AlertRule.is_enabled.is_(True),
            )
        )
    ).scalars().all()
    return [rule for rule in rows if rule_matches_endpoint(rule, endpoint)]


async def resolve_channels(session: AsyncSession, project_id: UUID, rule: AlertRule) -> list[AlertChannel]:
    stmt = select(AlertChannel).where(
        AlertChannel.project_id == project_id, AlertChannel.is_enabled.is_(True)
    )
    if rule.channel_ids:
        ids: list[UUID] = []
        for raw in rule.channel_ids:
            try:
                ids.append(UUID(str(raw)))
            except ValueError:
                continue
        if not ids:
            return []
        stmt = stmt.where(AlertChannel.id.in_(ids))
    return list((await session.execute(stmt.order_by(AlertChannel.created_at.asc()))).scalars().all())


async def enqueue_alert(
    session: AsyncSession,
    *,
    project_id: UUID,
    rule: AlertRule,
    channel: AlertChannel,
    endpoint: Endpoint,
    event_type: str,
    payload: dict[str, Any],
    hygiene: dict[str, Any],
    incident_id: UUID | None = None,
    dedupe_key: str,
    now: datetime,
    is_escalation: bool = False,
) -> AlertDelivery | None:
    # Quiet hours suppress non-critical notifications; critical alerts still page.
    if not is_escalation and rule.severity != "critical" and in_quiet_hours(hygiene, now):
        return None
    if not is_escalation:
        cooldown_minutes = int(rule.params.get("cooldown_minutes", hygiene.get("cooldown_minutes", 15)) or 0)
        cutoff = now - timedelta(minutes=cooldown_minutes)
        recent = (
            await session.execute(
                select(AlertDelivery).where(
                    AlertDelivery.rule_id == rule.id,
                    AlertDelivery.channel_id == channel.id,
                    AlertDelivery.endpoint_id == endpoint.id,
                    AlertDelivery.event_type == event_type,
                    AlertDelivery.created_at >= cutoff,
                    AlertDelivery.created_at <= now,
                )
            )
        ).scalars().all()
        for existing in recent:
            existing_key = (existing.payload or {}).get("dedupe_key") or f"{existing.event_type}:{existing.endpoint_id}:{existing.rule_id}"
            if cooldown_minutes > 0 and existing_key == dedupe_key:
                return None
            if cooldown_minutes == 0:
                return None
    delivery_payload = {
        **payload,
        "event": event_type,
        "severity": rule.severity,
        "rule_id": str(rule.id),
        "rule_name": rule.name,
        "dedupe_key": dedupe_key,
        "escalation": is_escalation,
    }
    delivery = AlertDelivery(
        rule_id=rule.id,
        incident_id=incident_id,
        endpoint_id=endpoint.id,
        channel_id=channel.id,
        event_type=event_type,
        severity=rule.severity,
        status="pending",
        attempts=0,
        payload=delivery_payload,
        next_attempt_at=now,
        created_at=now,
    )
    session.add(delivery)
    await session.flush()
    return delivery


async def dispatch_rule_event(
    session: AsyncSession,
    *,
    project: Project,
    endpoint: Endpoint,
    event_type: str,
    payload_base: dict[str, Any],
    settings: Settings,
    now: datetime | None = None,
    incident_id: UUID | None = None,
    dedupe_key: str | None = None,
    rule_type: str | None = None,
    metric: dict[str, Any] | None = None,
) -> list[AlertDelivery]:
    now = ensure_utc(now) or utcnow()
    _, suppressed = await endpoint_maintenance_state(session, project.id, endpoint, now)
    if suppressed:
        return []
    if incident_id is not None:
        incident = await session.get(Incident, incident_id)
        muted_until = ensure_utc(incident.muted_until) if incident is not None else None
        if muted_until is not None and muted_until > now:
            return []
    rule_type = rule_type or event_type
    rules = await matching_rules(session, project.id, rule_type, endpoint)
    if not rules:
        return []
    hygiene = await get_hygiene(session, project.id)
    deliveries: list[AlertDelivery] = []
    dashboard_base = settings.base_url.rstrip("/")
    for rule in rules:
        if rule_type == "latency":
            threshold_ms = rule.params.get("threshold_ms")
            metric = metric or {}
            if threshold_ms is not None and float(metric.get("latency_ms") or 0.0) < float(threshold_ms):
                continue
            if threshold_ms is None and not metric.get("latency_exceeded", False):
                continue
        payload = {
            **payload_base,
            "project": {"id": str(project.id), "name": project.name},
            "endpoint": {
                "id": str(endpoint.id),
                "name": endpoint.name,
                "method": endpoint.method,
                "path": endpoint.path,
                "service_id": str(endpoint.service_id),
            },
            "occurred_at": isoformat(now),
            "dashboard_url": (
                f"{dashboard_base}/incidents/{incident_id}" if incident_id else f"{dashboard_base}/endpoints/{endpoint.id}"
            ),
        }
        channels = await resolve_channels(session, project.id, rule)
        key = dedupe_key or f"{event_type}:{endpoint.id}:{rule.id}"
        for channel in channels:
            delivery = await enqueue_alert(
                session,
                project_id=project.id,
                rule=rule,
                channel=channel,
                endpoint=endpoint,
                event_type=event_type,
                payload=payload,
                hygiene=hygiene,
                incident_id=incident_id,
                dedupe_key=key,
                now=now,
            )
            if delivery is not None:
                deliveries.append(delivery)
    return deliveries


async def evaluate_metric_rules(
    session: AsyncSession,
    project: Project,
    endpoint: Endpoint,
    outcome: CheckOutcome,
    checked_at: datetime,
    settings: Settings,
) -> list[AlertDelivery]:
    checked_at = ensure_utc(checked_at) or utcnow()
    deliveries: list[AlertDelivery] = []

    # Error-rate rules
    for rule in await matching_rules(session, project.id, "error_rate", endpoint):
        threshold = float(rule.params.get("threshold_percent", 10.0))
        window_minutes = int(rule.params.get("window_minutes", 15))
        min_samples = int(rule.params.get("min_samples", 3))
        rows = (
            await session.execute(
                select(CheckResult).where(
                    CheckResult.endpoint_id == endpoint.id,
                    CheckResult.source == "active",
                    CheckResult.checked_at >= checked_at - timedelta(minutes=window_minutes),
                    CheckResult.checked_at <= checked_at,
                )
            )
        ).scalars().all()
        total = len(rows)
        if total < min_samples:
            continue
        failed = sum(1 for r in rows if r.error_type is not None or (r.status_code or 0) >= 500)
        rate = round(failed / total * 100.0, 2)
        if rate >= threshold:
            deliveries += await dispatch_rule_event(
                session,
                project=project,
                endpoint=endpoint,
                event_type="error_rate",
                payload_base={
                    "summary": f"Error rate is {rate}% over the last {window_minutes} minutes (threshold {threshold}%).",
                    "error_rate": rate,
                    "count": total,
                    "threshold_percent": threshold,
                    "window_minutes": window_minutes,
                },
                settings=settings,
                now=checked_at,
                dedupe_key=f"error_rate:{endpoint.id}:{rule.id}",
                rule_type="error_rate",
            )

    # 5xx spike rules
    for rule in await matching_rules(session, project.id, "status_5xx_spike", endpoint):
        threshold_count = int(rule.params.get("threshold_count", 3))
        window_minutes = int(rule.params.get("window_minutes", 5))
        rows = (
            await session.execute(
                select(CheckResult).where(
                    CheckResult.endpoint_id == endpoint.id,
                    CheckResult.source == "active",
                    CheckResult.checked_at >= checked_at - timedelta(minutes=window_minutes),
                    CheckResult.checked_at <= checked_at,
                    CheckResult.status_code >= 500,
                )
            )
        ).scalars().all()
        count_5xx = len(rows)
        if count_5xx >= threshold_count:
            deliveries += await dispatch_rule_event(
                session,
                project=project,
                endpoint=endpoint,
                event_type="status_5xx_spike",
                payload_base={
                    "summary": f"{count_5xx} 5xx responses in the last {window_minutes} minutes.",
                    "count": count_5xx,
                    "threshold_count": threshold_count,
                    "window_minutes": window_minutes,
                },
                settings=settings,
                now=checked_at,
                dedupe_key=f"status_5xx_spike:{endpoint.id}:{rule.id}",
                rule_type="status_5xx_spike",
            )

    # TLS certificate expiry rules
    if outcome.ssl_expires_at is not None:
        expiry = ensure_utc(outcome.ssl_expires_at)
        if expiry is not None:
            days_left = round((expiry - checked_at).total_seconds() / 86400.0, 1)
            for rule in await matching_rules(session, project.id, "ssl_expiring", endpoint):
                days_before = float(rule.params.get("days_before", 30))
                if days_left > days_before:
                    continue
                band = 7 if days_left <= 7 else (14 if days_left <= 14 else 30) if days_left <= 30 else int(days_before)
                deliveries += await dispatch_rule_event(
                    session,
                    project=project,
                    endpoint=endpoint,
                    event_type="ssl_expiring",
                    payload_base={
                        "summary": f"TLS certificate expires in {days_left} days ({isoformat(expiry)}).",
                        "days_left": days_left,
                        "ssl_expires_at": isoformat(expiry),
                    },
                    settings=settings,
                    now=checked_at,
                    dedupe_key=f"ssl_expiring:{endpoint.id}:{rule.id}:{band}",
                    rule_type="ssl_expiring",
                )
    return deliveries
