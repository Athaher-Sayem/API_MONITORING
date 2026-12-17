from __future__ import annotations

from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.errors import NotFoundError
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.core.time import ensure_utc, isoformat, utcnow
from apimon.db.enums import Role
from apimon.db.models import Endpoint, EndpointConfig, MetricRollup, SdkClient
from apimon.monitor.queries import (
    aggregate_rollups,
    choose_resolution,
    fetch_rollups,
    parse_range,
    summarize_rollups,
)
from apimon.scanner.service import get_project_or_404

router = APIRouter(prefix="/api/v1", tags=["real-traffic"])

CONNECTED_WINDOW_SECONDS = 300
PHP_SDK_PATH = Path(__file__).resolve().parents[2] / "sdk_assets" / "php" / "apimon.php"


@router.get("/sdks/php/apimon.php")
async def download_plain_php_sdk() -> PlainTextResponse:
    """Serve the dependency-free single-file PHP SDK (public, contains no secrets)."""
    if not PHP_SDK_PATH.is_file():
        raise NotFoundError("PHP SDK asset", "apimon.php")
    return PlainTextResponse(
        PHP_SDK_PATH.read_text(encoding="utf-8"),
        headers={"Content-Disposition": 'attachment; filename="apimon.php"'},
    )


def _serialize_sdk_client(client: SdkClient, now) -> dict:  # type: ignore[no-untyped-def]
    last_seen = ensure_utc(client.last_seen_at)
    connected = bool(last_seen is not None and (now - last_seen).total_seconds() <= CONNECTED_WINDOW_SECONDS)
    return {
        "id": str(client.id),
        "name": client.name,
        "language": client.language,
        "framework": client.framework,
        "sdk_version": client.sdk_version,
        "sampling_rate": client.sampling_rate,
        "last_seen_at": isoformat(client.last_seen_at),
        "last_heartbeat_at": isoformat(client.last_heartbeat_at),
        "connected": connected,
    }


@router.get("/projects/{project_id}/sdk-clients")
async def list_sdk_clients(
    project_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    now = utcnow()
    rows = (
        await db.execute(
            select(SdkClient).where(SdkClient.project_id == project_id).order_by(SdkClient.last_seen_at.desc())
        )
    ).scalars().all()
    return {"items": [_serialize_sdk_client(row, now) for row in rows]}


@router.get("/projects/{project_id}/real-traffic/overview")
async def real_traffic_overview(
    project_id: UUID,
    request: Request,
    range_key: str = Query(default="24h", alias="range"),
    start: str | None = None,
    end: str | None = None,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    now = utcnow()
    start_dt, end_dt = parse_range(range_key, start, end, now=now)
    resolution = choose_resolution(start_dt, end_dt, "auto")
    rollups = await fetch_rollups(
        db,
        project_id=project_id,
        start=start_dt,
        end=end_dt,
        resolution=resolution,
        source="real_traffic",
    )
    summary = summarize_rollups(rollups)
    series = aggregate_rollups(rollups)
    minutes = max(1.0, (end_dt - start_dt).total_seconds() / 60.0)
    rpm = round(summary["count"] / minutes, 2) if summary["count"] else 0.0

    endpoints = list(
        (
            await db.execute(
                select(Endpoint, EndpointConfig)
                .outerjoin(EndpointConfig, EndpointConfig.endpoint_id == Endpoint.id)
                .where(Endpoint.project_id == project_id, Endpoint.deleted_at.is_(None))
            )
        ).all()
    )
    meta = {endpoint.id: (endpoint, config) for endpoint, config in endpoints}

    by_endpoint: dict[UUID, list[MetricRollup]] = {}
    for rollup in rollups:
        by_endpoint.setdefault(rollup.endpoint_id, []).append(rollup)
    routes = []
    for endpoint_id, endpoint_rollups in by_endpoint.items():
        endpoint_info = meta.get(endpoint_id)
        if endpoint_info is None:
            continue
        endpoint, config = endpoint_info
        stats = summarize_rollups(endpoint_rollups)
        active_check = config is not None and not config.is_paused
        routes.append(
            {
                "method": endpoint.method,
                "path": endpoint.path,
                "count": stats["count"],
                "error_rate": stats["error_rate"],
                "avg_ms": stats["avg_ms"],
                "p95_ms": stats["p95_ms"],
                "endpoint_id": str(endpoint.id) if active_check else None,
                "_has_active_check": active_check,
            }
        )
    routes.sort(key=lambda item: item["count"], reverse=True)
    routes_without_checks = [
        {key: value for key, value in route.items() if key != "_has_active_check"}
        for route in routes
        if not route["_has_active_check"]
    ]
    checks_without_traffic = [
        {"endpoint_id": str(endpoint.id), "method": endpoint.method, "path": endpoint.path}
        for endpoint, config in endpoints
        if config is not None and not config.is_paused and endpoint.id not in by_endpoint
    ]
    routes_public = [{key: value for key, value in route.items() if key != "_has_active_check"} for route in routes]

    clients = (
        await db.execute(
            select(SdkClient).where(SdkClient.project_id == project_id).order_by(SdkClient.last_seen_at.desc())
        )
    ).scalars().all()
    settings = request.app.state.settings
    return {
        "range": {
            "range": range_key,
            "start": isoformat(start_dt),
            "end": isoformat(end_dt),
            "resolution": resolution,
        },
        "resolution": resolution,
        "summary": {
            "count": summary["count"],
            "rpm": rpm,
            "error_rate": summary["error_rate"],
            "avg_ms": summary["avg_ms"],
            "p95_ms": summary["p95_ms"],
        },
        "series": series,
        "routes": routes_public,
        "sdk_clients": [_serialize_sdk_client(client, now) for client in clients],
        "coverage": {
            "routes_without_checks": routes_without_checks,
            "checks_without_traffic": checks_without_traffic,
        },
        "ingest_url": f"{settings.base_url.rstrip('/')}/ingest/v1/batch",
    }
