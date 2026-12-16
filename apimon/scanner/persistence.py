from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.time import isoformat, utcnow
from apimon.db.models import Endpoint, EndpointConfig, Group, Project, ScanDiff, ScanRun, Service
from apimon.scanner.models import EndpointCandidate, ScanResult

COMPARE_FIELDS = (
    "description",
    "auth_required",
    "source_file",
    "framework",
    "confidence",
    "tags",
    "parameters",
    "related_tables",
)


def candidate_to_dict(candidate: EndpointCandidate) -> dict[str, Any]:
    return {
        "method": candidate.method,
        "path": candidate.path,
        "parameters": candidate.parameters,
        "auth_required": candidate.auth_required,
        "source_file": candidate.source_file,
        "source_line": candidate.source_line,
        "framework": candidate.framework,
        "description": candidate.description,
        "tags": candidate.tags,
        "confidence": candidate.confidence,
        "related_tables": candidate.related_tables,
        "source_origin": candidate.source_origin,
        "service_name": candidate.service_name,
        "group_name": candidate.group_name,
    }


async def ensure_service(session: AsyncSession, project: Project, name: str) -> Service:
    service = (
        await session.execute(
            select(Service).where(Service.project_id == project.id, Service.name == name)
        )
    ).scalar_one_or_none()
    if service is None:
        service = Service(project_id=project.id, name=name, base_url=project.base_url)
        session.add(service)
        await session.flush()
    elif service.deleted_at is not None:
        service.deleted_at = None
        service.base_url = project.base_url
        await session.flush()
    return service


async def ensure_group(session: AsyncSession, service: Service, name: str) -> Group:
    group = (
        await session.execute(
            select(Group).where(Group.service_id == service.id, Group.name == name)
        )
    ).scalar_one_or_none()
    if group is None:
        group = Group(service_id=service.id, name=name)
        session.add(group)
        await session.flush()
    elif group.deleted_at is not None:
        group.deleted_at = None
        await session.flush()
    return group


def default_config_values(method: str) -> dict[str, Any]:
    safe = method.upper() in {"GET", "HEAD"}
    return {
        "timeout_s": 10.0,
        "interval_s": 60,
        "expected_status": [200],
        "assertions": [],
        "max_latency_ms": None,
        "follow_redirects": False,
        "region_label": "default",
        "is_paused": not safe,
        "safety_acknowledged": False,
        "next_run_at": None if not safe else utcnow() + timedelta(seconds=5),
    }


async def create_endpoint_from_dict(
    session: AsyncSession,
    project: Project,
    data: dict[str, Any],
    *,
    is_manual: bool = False,
    service_cache: dict[str, Service] | None = None,
    group_cache: dict[tuple[UUID, str], Group] | None = None,
) -> Endpoint:
    service_name = data.get("service_name") or project.name
    service = (service_cache or {}).get(service_name)
    if service is None:
        service = await ensure_service(session, project, service_name)
        if service_cache is not None:
            service_cache[service_name] = service
    group_name = data.get("group_name") or "root"
    group_key = (service.id, group_name)
    group = (group_cache or {}).get(group_key)
    if group is None:
        group = await ensure_group(session, service, group_name)
        if group_cache is not None:
            group_cache[group_key] = group
    method = str(data["method"]).upper()
    path = str(data["path"])
    existing = (
        await session.execute(
            select(Endpoint).where(
                Endpoint.project_id == project.id,
                Endpoint.service_id == service.id,
                Endpoint.method == method,
                Endpoint.path == path,
            )
        )
    ).scalar_one_or_none()
    if existing is not None and existing.deleted_at is None:
        return existing
    if existing is not None:
        endpoint = existing
        endpoint.deleted_at = None
        endpoint.group_id = group.id
        endpoint.name = data.get("name")
        endpoint.description = data.get("description")
        endpoint.auth_required = data.get("auth_required")
        endpoint.source_file = data.get("source_file")
        endpoint.source_line = data.get("source_line")
        endpoint.framework = data.get("framework")
        endpoint.confidence = data.get("confidence", "medium")
        endpoint.tags = list(data.get("tags") or [])
        endpoint.parameters = list(data.get("parameters") or [])
        endpoint.related_tables = list(data.get("related_tables") or [])
        endpoint.source_origin = "manual" if is_manual else data.get("source_origin", "code")
        endpoint.is_manual = is_manual
        endpoint.updated_at = utcnow()
        config = (
            await session.execute(select(EndpointConfig).where(EndpointConfig.endpoint_id == endpoint.id))
        ).scalar_one_or_none()
        if config is None:
            session.add(EndpointConfig(endpoint_id=endpoint.id, **default_config_values(method)))
        else:
            for key, value in default_config_values(method).items():
                setattr(config, key, value)
        await session.flush()
        return endpoint
    endpoint = Endpoint(
        project_id=project.id,
        service_id=service.id,
        group_id=group.id,
        method=method,
        path=path,
        name=data.get("name"),
        description=data.get("description"),
        auth_required=data.get("auth_required"),
        source_file=data.get("source_file"),
        source_line=data.get("source_line"),
        framework=data.get("framework"),
        confidence=data.get("confidence", "medium"),
        tags=list(data.get("tags") or []),
        parameters=list(data.get("parameters") or []),
        related_tables=list(data.get("related_tables") or []),
        source_origin="manual" if is_manual else data.get("source_origin", "code"),
        is_manual=is_manual,
    )
    session.add(endpoint)
    await session.flush()
    session.add(EndpointConfig(endpoint_id=endpoint.id, **default_config_values(method)))
    await session.flush()
    return endpoint


async def _existing_endpoints(session: AsyncSession, project_id: UUID) -> list[Endpoint]:
    stmt = (
        select(Endpoint)
        .where(Endpoint.project_id == project_id, Endpoint.deleted_at.is_(None))
        .order_by(Endpoint.path, Endpoint.method)
    )
    return list((await session.execute(stmt)).scalars().all())


def _endpoint_snapshot(endpoint: Endpoint, service_name: str, group_name: str | None) -> dict[str, Any]:
    return {
        "id": str(endpoint.id),
        "method": endpoint.method,
        "path": endpoint.path,
        "name": endpoint.name,
        "description": endpoint.description,
        "auth_required": endpoint.auth_required,
        "source_file": endpoint.source_file,
        "source_line": endpoint.source_line,
        "framework": endpoint.framework,
        "confidence": endpoint.confidence,
        "tags": endpoint.tags,
        "parameters": endpoint.parameters,
        "related_tables": endpoint.related_tables,
        "source_origin": endpoint.source_origin,
        "service_name": service_name,
        "group_name": group_name,
    }


async def _names_for_endpoints(session: AsyncSession, endpoints: list[Endpoint]) -> tuple[dict[UUID, str], dict[UUID, str]]:
    service_ids = {e.service_id for e in endpoints}
    group_ids = {e.group_id for e in endpoints if e.group_id}
    services = {s.id: s.name for s in (await session.execute(select(Service).where(Service.id.in_(service_ids)))).scalars()} if service_ids else {}
    groups = {g.id: g.name for g in (await session.execute(select(Group).where(Group.id.in_(group_ids)))).scalars()} if group_ids else {}
    return services, groups


async def apply_initial_scan(session: AsyncSession, project: Project, result: ScanResult, scan_run: ScanRun) -> list[ScanDiff]:
    diffs: list[ScanDiff] = []
    service_cache: dict[str, Service] = {}
    group_cache: dict[tuple[UUID, str], Group] = {}
    now = utcnow()
    seen_keys: set[tuple[str, str]] = set()
    for candidate in result.endpoints:
        key = (candidate.method.upper(), candidate.path)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        data = candidate_to_dict(candidate)
        endpoint = await create_endpoint_from_dict(
            session, project, data, service_cache=service_cache, group_cache=group_cache
        )
        diffs.append(
            ScanDiff(
                scan_run_id=scan_run.id,
                endpoint_id=endpoint.id,
                change_type="added",
                before=None,
                after=data,
                status="approved",
                reviewed_at=now,
            )
        )
    session.add_all(diffs)
    await session.flush()
    return diffs


async def create_rescan_diffs(session: AsyncSession, project: Project, result: ScanResult, scan_run: ScanRun) -> list[ScanDiff]:
    existing = await _existing_endpoints(session, project.id)
    services, groups = await _names_for_endpoints(session, existing)
    existing_by_key = {(e.method.upper(), e.path): e for e in existing}
    incoming_by_key = {(c.method.upper(), c.path): c for c in result.endpoints}
    diffs: list[ScanDiff] = []
    for key, candidate in incoming_by_key.items():
        data = candidate_to_dict(candidate)
        current = existing_by_key.get(key)
        if current is None:
            diffs.append(
                ScanDiff(
                    scan_run_id=scan_run.id,
                    endpoint_id=None,
                    change_type="added",
                    before=None,
                    after=data,
                    status="pending",
                )
            )
            continue
        before = _endpoint_snapshot(current, services.get(current.service_id, ""), groups.get(current.group_id) if current.group_id else None)
        changed = False
        for field in COMPARE_FIELDS:
            if field == "source_file":
                # Enrichment differences alone are not catalog changes.
                continue
            if before.get(field) != data.get(field):
                changed = True
                break
        current_group = groups.get(current.group_id) if current.group_id else "root"
        if current_group != data.get("group_name"):
            changed = True
        if changed:
            diffs.append(
                ScanDiff(
                    scan_run_id=scan_run.id,
                    endpoint_id=current.id,
                    change_type="changed",
                    before=before,
                    after=data,
                    status="pending",
                )
            )
    for key, current in existing_by_key.items():
        if key not in incoming_by_key:
            before = _endpoint_snapshot(current, services.get(current.service_id, ""), groups.get(current.group_id) if current.group_id else None)
            diffs.append(
                ScanDiff(
                    scan_run_id=scan_run.id,
                    endpoint_id=current.id,
                    change_type="removed",
                    before=before,
                    after=None,
                    status="pending",
                )
            )
    session.add_all(diffs)
    await session.flush()
    return diffs


async def approve_diffs(session: AsyncSession, project: Project, diffs: list[ScanDiff]) -> dict[str, int]:
    counts = {"approved": 0, "skipped": 0}
    now = utcnow()
    service_cache: dict[str, Service] = {}
    group_cache: dict[tuple[UUID, str], Group] = {}
    for diff in diffs:
        if diff.status != "pending":
            counts["skipped"] += 1
            continue
        data = diff.after or {}
        if diff.change_type == "added":
            endpoint = await create_endpoint_from_dict(
                session, project, data, service_cache=service_cache, group_cache=group_cache
            )
            diff.endpoint_id = endpoint.id
        elif diff.change_type == "changed" and diff.endpoint_id is not None:
            changed_endpoint = await session.get(Endpoint, diff.endpoint_id)
            if changed_endpoint is not None and changed_endpoint.deleted_at is None:
                if data.get("service_name"):
                    service = await ensure_service(session, project, data["service_name"])
                    changed_endpoint.service_id = service.id
                    if data.get("group_name"):
                        group = await ensure_group(session, service, data["group_name"])
                        changed_endpoint.group_id = group.id
                for field in ("description", "auth_required", "source_file", "source_line", "framework", "confidence", "tags", "parameters", "related_tables"):
                    if field in data:
                        setattr(changed_endpoint, field, data[field])
                changed_endpoint.updated_at = now
        elif diff.change_type == "removed" and diff.endpoint_id is not None:
            removed_endpoint = await session.get(Endpoint, diff.endpoint_id)
            if removed_endpoint is not None and removed_endpoint.deleted_at is None:
                removed_endpoint.deleted_at = now
                config = (
                    await session.execute(select(EndpointConfig).where(EndpointConfig.endpoint_id == removed_endpoint.id))
                ).scalar_one_or_none()
                if config is not None:
                    config.is_paused = True
                    config.next_run_at = None
        diff.status = "approved"
        diff.reviewed_at = now
        counts["approved"] += 1
    await session.flush()
    return counts


async def reject_diffs(session: AsyncSession, diffs: list[ScanDiff]) -> dict[str, int]:
    now = utcnow()
    count = 0
    for diff in diffs:
        if diff.status != "pending":
            continue
        diff.status = "rejected"
        diff.reviewed_at = now
        count += 1
    await session.flush()
    return {"rejected": count}


def serialize_diff(diff: ScanDiff) -> dict[str, Any]:
    return {
        "id": str(diff.id),
        "scan_run_id": str(diff.scan_run_id),
        "endpoint_id": str(diff.endpoint_id) if diff.endpoint_id else None,
        "change_type": diff.change_type,
        "before": diff.before,
        "after": diff.after,
        "status": diff.status,
        "created_at": isoformat(diff.created_at),
        "reviewed_at": isoformat(diff.reviewed_at),
    }


def serialize_scan(scan: ScanRun, diffs: list[ScanDiff] | None = None, *, stack: list[str] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": str(scan.id),
        "project_id": str(scan.project_id),
        "source_ref": scan.source_ref,
        "branch": scan.branch,
        "status": scan.status,
        "started_at": isoformat(scan.started_at),
        "finished_at": isoformat(scan.finished_at),
        "files_scanned": scan.files_scanned,
        "files_skipped": scan.files_skipped,
        "endpoint_count": scan.endpoint_count,
        "warnings": scan.warnings,
        "error": scan.error,
        "stats": scan.stats,
    }
    payload["stack"] = stack if stack is not None else scan.stats.get("stack", [])
    if diffs is not None:
        payload["diffs"] = [serialize_diff(d) for d in diffs]
    return payload


def serialize_endpoint(
    endpoint: Endpoint,
    config: EndpointConfig | None,
    *,
    service_name: str | None = None,
    group_name: str | None = None,
    health: str | None = None,
) -> dict[str, Any]:
    paused = config.is_paused if config is not None else endpoint.method.upper() not in {"GET", "HEAD"}
    if paused:
        status = "paused"
    elif health:
        status = health
    elif endpoint.health_state in {"healthy", "degraded", "down"}:
        status = endpoint.health_state
    else:
        status = "unknown"
    return {
        "id": str(endpoint.id),
        "project_id": str(endpoint.project_id),
        "service_id": str(endpoint.service_id),
        "service_name": service_name,
        "group_id": str(endpoint.group_id) if endpoint.group_id else None,
        "group_name": group_name,
        "method": endpoint.method,
        "path": endpoint.path,
        "name": endpoint.name,
        "description": endpoint.description,
        "auth_required": endpoint.auth_required,
        "source_file": endpoint.source_file,
        "source_line": endpoint.source_line,
        "framework": endpoint.framework,
        "confidence": endpoint.confidence,
        "tags": endpoint.tags,
        "parameters": endpoint.parameters,
        "related_tables": endpoint.related_tables,
        "source_origin": endpoint.source_origin,
        "is_manual": endpoint.is_manual,
        "is_paused": paused,
        "status": status,
        "url_override": config.url_override if config else None,
        "query_params": config.query_params if config else {},
        "body_template": config.body_template if config else None,
        "timeout_s": config.timeout_s if config else 10.0,
        "interval_s": config.interval_s if config else 60,
        "expected_status": config.expected_status if config else [200],
        "assertions": config.assertions if config else [],
        "max_latency_ms": config.max_latency_ms if config else None,
        "follow_redirects": config.follow_redirects if config else False,
        "region_label": config.region_label if config else "default",
        "safety_acknowledged": config.safety_acknowledged if config else False,
        "headers_configured": bool(config and config.headers_encrypted),
        "next_run_at": isoformat(config.next_run_at) if config else None,
        "last_run_at": isoformat(config.last_run_at) if config else None,
        "last_status_code": endpoint.last_status_code,
        "last_latency_ms": endpoint.last_latency_ms,
        "last_checked_at": isoformat(endpoint.last_checked_at),
        "consecutive_failures": endpoint.consecutive_failures,
        "consecutive_successes": endpoint.consecutive_successes,
        "created_at": isoformat(endpoint.created_at),
        "updated_at": isoformat(endpoint.updated_at),
    }
