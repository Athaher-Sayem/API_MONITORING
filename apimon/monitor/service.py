from __future__ import annotations

import base64
import json
import re
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apimon.core.config import Settings
from apimon.core.errors import AppError
from apimon.core.project_auth import decrypt_auth
from apimon.core.security.crypto import SecretBox
from apimon.core.time import isoformat, utcnow
from apimon.db.models import CheckResult, Endpoint, EndpointConfig, Project, Service
from apimon.monitor.results import serialize_result, store_check_result
from apimon.monitor.runner import CheckOutcome, CheckTarget, run_check


def _decrypt_headers(box: SecretBox | None, encrypted: str | None) -> dict[str, str]:
    if not encrypted or box is None:
        return {}
    try:
        plaintext = box.decrypt(encrypted)
        parsed = json.loads(plaintext or "{}")
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items()}
    except Exception:
        return {}
    return {}


def build_target(
    endpoint: Endpoint,
    config: EndpointConfig,
    project: Project,
    service: Service | None,
    box: SecretBox | None,
) -> CheckTarget:
    base_url = (project.base_url or (service.base_url if service else None) or "").rstrip("/")
    query_params: dict[str, Any] = dict(config.query_params or {})
    headers = _decrypt_headers(box, config.headers_encrypted)

    auth = decrypt_auth(box, project.auth_config_encrypted) if box is not None else None
    if auth:
        if project.auth_type == "bearer" and auth.get("token"):
            headers["Authorization"] = f"Bearer {auth['token']}"
        elif project.auth_type == "basic":
            raw = f"{auth.get('username', '')}:{auth.get('password', '')}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
        elif project.auth_type == "api_key" and auth.get("value"):
            if auth.get("in") == "query":
                query_params[str(auth.get("name") or "api_key")] = auth["value"]
            else:
                headers[str(auth.get("name") or "X-API-Key")] = str(auth["value"])

    if config.url_override:
        url = config.url_override.strip()
        if url.startswith("/"):
            if not base_url:
                raise AppError("missing_base_url", "Set a project base URL or a full URL override", status_code=400)
            url = base_url + url
        if not url.startswith(("http://", "https://")):
            raise AppError("invalid_url", "Endpoint URL must start with http:// or https://", status_code=400)
    else:
        if not base_url:
            raise AppError("missing_base_url", "Set a base URL for the project before running checks", status_code=400)
        path = re.sub(r"\{[^}]+\}", "1", endpoint.path)
        url = base_url + (path if path.startswith("/") else "/" + path)

    return CheckTarget(
        method=endpoint.method.upper(),
        url=url,
        headers=headers,
        query_params=query_params,
        body=config.body_template,
        timeout_s=float(config.timeout_s or 10.0),
        expected_status=list(config.expected_status or [200]),
        assertions=list(config.assertions or []),
        max_latency_ms=config.max_latency_ms,
        follow_redirects=bool(config.follow_redirects),
        region_label=config.region_label or "default",
    )


def _configuration_outcome(message: str) -> CheckOutcome:
    return CheckOutcome(
        total_ms=0.0,
        dns_ms=None,
        connect_ms=None,
        tls_ms=None,
        ttfb_ms=None,
        transfer_ms=None,
        status_code=None,
        response_size=None,
        error_type="configuration_error",
        error_message=message,
        assertion_failures=[],
        response_headers={},
        body_snippet=None,
        success=False,
        latency_exceeded=False,
    )


async def execute_check_for_endpoint(
    session: AsyncSession,
    endpoint: Endpoint,
    config: EndpointConfig,
    project: Project,
    service: Service | None,
    settings: Settings,
    box: SecretBox | None,
    *,
    source: str = "active",
    checked_at: datetime | None = None,
    client_app_id: UUID | None = None,
    trace_id: str | None = None,
) -> tuple[CheckOutcome, CheckResult]:
    checked_at = checked_at or utcnow()
    target: CheckTarget | None = None
    try:
        target = build_target(endpoint, config, project, service, box)
        outcome = await run_check(target, allowlist=settings.ssrf_allowlist)
    except AppError as exc:
        outcome = _configuration_outcome(exc.message)
    request_path = urlsplit(target.url).path if target is not None else endpoint.path
    from apimon.incidents.engine import process_check_outcome
    from apimon.incidents.maintenance import endpoint_maintenance_state

    in_maintenance, _ = await endpoint_maintenance_state(session, endpoint.project_id, endpoint, checked_at)
    result = await store_check_result(
        session,
        endpoint.id,
        outcome,
        source=source,
        checked_at=checked_at,
        request_method=target.method if target else endpoint.method,
        request_path=request_path,
        client_app_id=client_app_id,
        trace_id=trace_id,
        endpoint=None,
        in_maintenance=in_maintenance,
    )
    config.last_run_at = checked_at
    if not in_maintenance:
        await process_check_outcome(
            session, endpoint, config, outcome, checked_at, settings=settings, project=project
        )
    endpoint.last_status_code = outcome.status_code
    endpoint.last_latency_ms = outcome.total_ms
    endpoint.last_checked_at = checked_at
    await session.flush()
    return outcome, result


def event_payload(endpoint: Endpoint, outcome: CheckOutcome, result: CheckResult) -> dict[str, Any]:
    return {
        "type": "check.completed",
        "endpoint_id": str(endpoint.id),
        "project_id": str(endpoint.project_id),
        "result_id": str(result.id),
        "method": endpoint.method,
        "path": endpoint.path,
        "status": outcome.status_code,
        "success": outcome.success,
        "health": endpoint.health_state,
        "latency_ms": outcome.total_ms,
        "at": isoformat(result.checked_at),
    }


async def run_endpoint_check_by_id(
    session_factory: async_sessionmaker[AsyncSession],
    endpoint_id: UUID,
    settings: Settings,
    secret_box: SecretBox | None,
    *,
    event_bus: Any = None,
) -> tuple[CheckOutcome, CheckResult] | None:
    async with session_factory() as session:
        row = (
            await session.execute(
                select(Endpoint, EndpointConfig, Project, Service)
                .join(EndpointConfig, EndpointConfig.endpoint_id == Endpoint.id)
                .join(Project, Project.id == Endpoint.project_id)
                .join(Service, Service.id == Endpoint.service_id, isouter=True)
                .where(Endpoint.id == endpoint_id, Endpoint.deleted_at.is_(None), Project.deleted_at.is_(None))
            )
        ).first()
        if row is None:
            return None
        endpoint, config, project, service = row
        if config.is_paused:
            return None
        if endpoint.method.upper() not in {"GET", "HEAD"} and not config.safety_acknowledged:
            config.is_paused = True
            config.next_run_at = None
            await session.commit()
            return None
        outcome, result = await execute_check_for_endpoint(
            session, endpoint, config, project, service, settings, secret_box
        )
        await session.commit()
        if event_bus is not None:
            await event_bus.publish(event_payload(endpoint, outcome, result))
        return outcome, result


def serialize_outcome(outcome: CheckOutcome, result: CheckResult) -> dict[str, Any]:
    base = serialize_result(result)
    base.update(
        {
            "result_id": str(result.id),
            "success": outcome.success,
            "latency_exceeded": outcome.latency_exceeded,
            "dns_ms": outcome.dns_ms,
            "connect_ms": outcome.connect_ms,
            "tls_ms": outcome.tls_ms,
            "ttfb_ms": outcome.ttfb_ms,
            "transfer_ms": outcome.transfer_ms,
        }
    )
    return base
