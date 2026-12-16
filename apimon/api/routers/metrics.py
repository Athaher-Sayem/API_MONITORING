from __future__ import annotations

import csv
import io
from datetime import timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.errors import AppError, NotFoundError
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.core.time import isoformat, utcnow
from apimon.db.enums import Role
from apimon.db.models import (
    CheckResult,
    Endpoint,
    EndpointConfig,
    Incident,
    MetricRollup,
    Project,
    Service,
)
from apimon.monitor.queries import (
    aggregate_rollups,
    choose_resolution,
    delta_percent,
    detect_anomaly,
    fetch_rollups,
    parse_range,
    summarize_rollups,
)
from apimon.monitor.results import serialize_result
from apimon.monitor.service import execute_check_for_endpoint, serialize_outcome
from apimon.scanner.service import get_project_or_404

router = APIRouter(prefix="/api/v1", tags=["monitoring"])


async def _load_endpoint_full(db: AsyncSession, endpoint_id: UUID) -> tuple[Endpoint, EndpointConfig, Project, Service | None]:
    row = (
        await db.execute(
            select(Endpoint, EndpointConfig, Project, Service)
            .join(EndpointConfig, EndpointConfig.endpoint_id == Endpoint.id, isouter=True)
            .join(Project, Project.id == Endpoint.project_id)
            .join(Service, Service.id == Endpoint.service_id, isouter=True)
            .where(Endpoint.id == endpoint_id, Endpoint.deleted_at.is_(None))
        )
    ).first()
    if row is None:
        raise NotFoundError("Endpoint", endpoint_id)
    endpoint, config, project, service = row
    if config is None:
        config = EndpointConfig(
            endpoint_id=endpoint.id,
            is_paused=endpoint.method not in {"GET", "HEAD"},
            next_run_at=None if endpoint.method not in {"GET", "HEAD"} else utcnow() + timedelta(seconds=5),
        )
        db.add(config)
        await db.flush()
    return endpoint, config, project, service


def _range_meta(range_key: str, start, end, resolution: str) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    return {
        "range": range_key,
        "start": isoformat(start),
        "end": isoformat(end),
        "resolution": resolution,
    }


@router.get("/projects/{project_id}/metrics/timeseries")
async def project_timeseries(
    project_id: UUID,
    range_key: str = Query(default="24h", alias="range"),
    start: str | None = None,
    end: str | None = None,
    resolution: str = "auto",
    endpoint_id: UUID | None = None,
    source: str | None = None,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    start_dt, end_dt = parse_range(range_key, start, end)
    resolved = choose_resolution(start_dt, end_dt, resolution)
    rows = await fetch_rollups(
        db,
        project_id=project_id,
        start=start_dt,
        end=end_dt,
        resolution=resolved,
        endpoint_id=endpoint_id,
        source=source,
    )
    series = aggregate_rollups(rows)
    return {
        "range": _range_meta(range_key, start_dt, end_dt, resolved),
        "resolution": resolved,
        "series": series,
        "summary": summarize_rollups(rows),
    }


@router.get("/projects/{project_id}/metrics/summary")
async def project_summary(
    project_id: UUID,
    range_key: str = Query(default="24h", alias="range"),
    start: str | None = None,
    end: str | None = None,
    source: str | None = None,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    start_dt, end_dt = parse_range(range_key, start, end)
    rows = await fetch_rollups(
        db, project_id=project_id, start=start_dt, end=end_dt, resolution="1m", source=source
    )
    if not rows:
        rows = await fetch_rollups(
            db, project_id=project_id, start=start_dt, end=end_dt, resolution="1h", source=source
        )
    if not rows:
        rows = await fetch_rollups(
            db, project_id=project_id, start=start_dt, end=end_dt, resolution="1d", source=source
        )
    return {
        "range": _range_meta(range_key, start_dt, end_dt, "auto"),
        "summary": summarize_rollups(rows),
    }


@router.get("/projects/{project_id}/overview")
async def project_overview(
    project_id: UUID,
    range_key: str = Query(default="24h", alias="range"),
    start: str | None = None,
    end: str | None = None,
    source: str | None = None,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    start_dt, end_dt = parse_range(range_key, start, end)
    resolution = choose_resolution(start_dt, end_dt, "auto")
    span = end_dt - start_dt
    rows = await fetch_rollups(
        db, project_id=project_id, start=start_dt, end=end_dt, resolution=resolution, source=source
    )
    previous_rows = await fetch_rollups(
        db,
        project_id=project_id,
        start=start_dt - span,
        end=start_dt,
        resolution=choose_resolution(start_dt - span, start_dt, "auto"),
        source=source,
    )
    summary = summarize_rollups(rows)
    previous = summarize_rollups(previous_rows)
    series = aggregate_rollups(rows)

    rows_endpoint = (
        await db.execute(
            select(Endpoint, EndpointConfig, Service.name)
            .join(EndpointConfig, EndpointConfig.endpoint_id == Endpoint.id, isouter=True)
            .join(Service, Service.id == Endpoint.service_id, isouter=True)
            .where(Endpoint.project_id == project_id, Endpoint.deleted_at.is_(None))
        )
    ).all()
    status_counts = {"total": 0, "healthy": 0, "degraded": 0, "down": 0, "paused": 0, "unknown": 0}
    endpoint_meta: dict[UUID, dict[str, Any]] = {}
    for endpoint, config, service_name in rows_endpoint:
        status_counts["total"] += 1
        paused = config.is_paused if config is not None else endpoint.method not in {"GET", "HEAD"}
        if paused:
            status_counts["paused"] += 1
        else:
            state = endpoint.health_state if endpoint.health_state in {"healthy", "degraded", "down"} else "unknown"
            status_counts[state] += 1
        endpoint_meta[endpoint.id] = {
            "endpoint_id": str(endpoint.id),
            "method": endpoint.method,
            "path": endpoint.path,
            "name": endpoint.name,
            "service_name": service_name,
            "group_id": str(endpoint.group_id) if endpoint.group_id else None,
            "is_paused": paused,
            "health": "paused" if paused else (endpoint.health_state or "unknown"),
            "last_status_code": endpoint.last_status_code,
            "last_latency_ms": endpoint.last_latency_ms,
            "last_checked_at": isoformat(endpoint.last_checked_at),
        }

    ongoing_incidents = list(
        (
            await db.execute(
                select(Incident).where(Incident.project_id == project_id, Incident.status != "resolved")
            )
        ).scalars().all()
    )
    if status_counts["down"] > 0 or any(i.severity == "critical" for i in ongoing_incidents):
        overall_status = "major_outage"
    elif status_counts["degraded"] > 0 or ongoing_incidents:
        overall_status = "partial_degradation"
    else:
        overall_status = "operational"

    by_endpoint: dict[UUID, list[MetricRollup]] = {}
    for row in rows:
        by_endpoint.setdefault(row.endpoint_id, []).append(row)
    endpoint_stats: list[dict[str, Any]] = []
    for ep_id, ep_rows in by_endpoint.items():
        if ep_id not in endpoint_meta:
            continue
        stats = summarize_rollups(ep_rows)
        endpoint_stats.append({**endpoint_meta[ep_id], **stats})
    slowest = sorted(endpoint_stats, key=lambda item: item["avg_ms"], reverse=True)[:5]
    most_failing = sorted(
        [item for item in endpoint_stats if item["error_count"] > 0],
        key=lambda item: (item["error_rate"], item["error_count"]),
        reverse=True,
    )[:5]
    stats_by_endpoint = {item["endpoint_id"]: item for item in endpoint_stats}
    endpoint_rows = []
    for ep_id, meta in endpoint_meta.items():
        stats = stats_by_endpoint.get(str(ep_id), {})
        endpoint_rows.append(
            {
                **meta,
                "count": stats.get("count", 0),
                "avg_ms": stats.get("avg_ms", 0.0),
                "p95_ms": stats.get("p95_ms", 0.0),
                "uptime_percent": stats.get("uptime_percent", 100.0),
                "error_rate": stats.get("error_rate", 0.0),
                "error_count": stats.get("error_count", 0),
            }
        )

    return {
        "range": _range_meta(range_key, start_dt, end_dt, resolution),
        "resolution": resolution,
        "status": overall_status,
        "status_counts": status_counts,
        "open_incidents": len(ongoing_incidents),
        "summary": summary,
        "previous": previous,
        "deltas": {
            "uptime_percent": round(summary["uptime_percent"] - previous["uptime_percent"], 4),
            "avg_ms": delta_percent(summary["avg_ms"], previous["avg_ms"]),
            "p95_ms": delta_percent(summary["p95_ms"], previous["p95_ms"]),
            "count": delta_percent(float(summary["count"]), float(previous["count"])),
            "error_rate": round(summary["error_rate"] - previous["error_rate"], 3),
        },
        "series": series,
        "slowest": slowest,
        "most_failing": most_failing,
        "status_distribution": {
            "2xx": summary["status_2xx"],
            "3xx": summary["status_3xx"],
            "4xx": summary["status_4xx"],
            "5xx": summary["status_5xx"],
            "timeout": summary["timeout_count"],
            "network_error": summary["network_error_count"],
        },
        "endpoints": endpoint_rows,
    }


@router.get("/endpoints/{endpoint_id}/metrics")
async def endpoint_metrics(
    endpoint_id: UUID,
    range_key: str = Query(default="24h", alias="range"),
    start: str | None = None,
    end: str | None = None,
    resolution: str = "auto",
    source: str | None = None,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    endpoint, _, project, _ = await _load_endpoint_full(db, endpoint_id)
    start_dt, end_dt = parse_range(range_key, start, end)
    resolved = choose_resolution(start_dt, end_dt, resolution)
    rows = await fetch_rollups(
        db,
        project_id=project.id,
        start=start_dt,
        end=end_dt,
        resolution=resolved,
        endpoint_id=endpoint.id,
        source=source,
    )
    baseline_rows = await fetch_rollups(
        db,
        project_id=project.id,
        start=end_dt - timedelta(days=7),
        end=end_dt,
        resolution="1h",
        endpoint_id=endpoint.id,
        source=source,
    )
    summary = summarize_rollups(rows)
    summary["anomaly"] = detect_anomaly(baseline_rows)
    return {
        "range": _range_meta(range_key, start_dt, end_dt, resolved),
        "resolution": resolved,
        "summary": summary,
        "series": aggregate_rollups(rows),
    }


def _results_filters(endpoint_id: UUID, start_dt, end_dt, status: str, source: str | None):  # type: ignore[no-untyped-def]
    conditions = [CheckResult.endpoint_id == endpoint_id, CheckResult.checked_at >= start_dt, CheckResult.checked_at <= end_dt]
    if source:
        conditions.append(CheckResult.source == source)
    if status == "errors":
        conditions.append((CheckResult.error_type.is_not(None)) | (CheckResult.status_code >= 500))
    elif status == "success":
        conditions.append(CheckResult.error_type.is_(None))
    return conditions


@router.get("/endpoints/{endpoint_id}/results")
async def endpoint_results(
    endpoint_id: UUID,
    range_key: str = Query(default="24h", alias="range"),
    start: str | None = None,
    end: str | None = None,
    status: str = Query(default="all", pattern="^(all|errors|success)$"),
    source: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    endpoint, _, _, _ = await _load_endpoint_full(db, endpoint_id)
    start_dt, end_dt = parse_range(range_key, start, end)
    conditions = _results_filters(endpoint.id, start_dt, end_dt, status, source)
    total = int((await db.execute(select(func.count()).select_from(CheckResult).where(*conditions))).scalar_one())
    rows = (
        await db.execute(
            select(CheckResult)
            .where(*conditions)
            .order_by(CheckResult.checked_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()
    return {
        "items": [serialize_result(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "range": _range_meta(range_key, start_dt, end_dt, "raw"),
    }


@router.get("/endpoints/{endpoint_id}/results.csv")
async def endpoint_results_csv(
    endpoint_id: UUID,
    range_key: str = Query(default="24h", alias="range"),
    start: str | None = None,
    end: str | None = None,
    status: str = Query(default="all", pattern="^(all|errors|success)$"),
    source: str | None = None,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    endpoint, _, _, _ = await _load_endpoint_full(db, endpoint_id)
    start_dt, end_dt = parse_range(range_key, start, end)
    conditions = _results_filters(endpoint.id, start_dt, end_dt, status, source)
    rows = (
        await db.execute(
            select(CheckResult).where(*conditions).order_by(CheckResult.checked_at.desc()).limit(50000)
        )
    ).scalars().all()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "checked_at",
            "source",
            "request_method",
            "request_path",
            "status_code",
            "total_ms",
            "dns_ms",
            "connect_ms",
            "tls_ms",
            "ttfb_ms",
            "transfer_ms",
            "response_size",
            "error_type",
            "error_message",
            "assertion_failures",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                isoformat(row.checked_at),
                row.source,
                row.request_method,
                row.request_path,
                row.status_code if row.status_code is not None else "",
                row.total_ms,
                row.dns_ms if row.dns_ms is not None else "",
                row.connect_ms if row.connect_ms is not None else "",
                row.tls_ms if row.tls_ms is not None else "",
                row.ttfb_ms if row.ttfb_ms is not None else "",
                row.transfer_ms if row.transfer_ms is not None else "",
                row.response_size if row.response_size is not None else "",
                row.error_type or "",
                (row.error_message or "").replace("\n", " "),
                "; ".join(row.assertion_failures or []),
            ]
        )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="endpoint-{endpoint.id}-results.csv"'},
    )


@router.post("/endpoints/{endpoint_id}/run")
async def run_endpoint_now(
    endpoint_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    endpoint, config, project, service = await _load_endpoint_full(db, endpoint_id)
    if endpoint.method.upper() not in {"GET", "HEAD"} and not config.safety_acknowledged:
        raise AppError(
            "safety_acknowledgement_required",
            "Write requests can have side effects. Acknowledge safety before running this endpoint.",
            status_code=400,
        )
    outcome, result = await execute_check_for_endpoint(
        db,
        endpoint,
        config,
        project,
        service,
        request.app.state.settings,
        request.app.state.secret_box,
    )
    await db.commit()
    runtime = getattr(request.app.state, "runtime", None)
    event_bus = getattr(runtime, "event_bus", None) if runtime is not None else None
    if event_bus is not None:
        await event_bus.publish(
            {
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
        )
    return serialize_outcome(outcome, result)
