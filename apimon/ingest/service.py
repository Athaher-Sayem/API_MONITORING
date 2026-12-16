from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.config import Settings
from apimon.core.time import ensure_utc, utcnow
from apimon.db.models import (
    CheckResult,
    Endpoint,
    EndpointConfig,
    IngestBatchReceipt,
    MetricRollup,
    Project,
    SdkClient,
)
from apimon.ingest.models import BatchPayload, SdkRecord
from apimon.monitor.histogram import Histogram
from apimon.monitor.results import RESOLUTIONS, bucket_start
from apimon.scanner.extractors_common import normalize_path
from apimon.scanner.persistence import ensure_group, ensure_service

REAL_TRAFFIC_SOURCE = "real_traffic"


def normalize_sdk_route(route: str) -> str:
    """Normalize a route into a low-cardinality pattern; raw numeric/UUID segments become {id}."""
    path = normalize_path(route)
    segments = []
    for segment in path.split("/"):
        lower = segment.strip().lower()
        if not lower:
            segments.append(segment)
            continue
        if segment.startswith("{") and segment.endswith("}"):
            segments.append(segment)
        elif lower.isdigit() or (len(lower) >= 8 and all(ch in "0123456789abcdef-" for ch in lower)) or lower.startswith(":"):
            segments.append("{id}")
        else:
            segments.append(segment)
    normalized = "/".join(segments) or "/"
    return normalized if normalized.startswith("/") else "/" + normalized


@dataclass
class RollupAccumulator:
    count: int = 0
    success_count: int = 0
    error_count: int = 0
    min_ms: float = 0.0
    max_ms: float = 0.0
    sum_ms: float = 0.0
    status_2xx: int = 0
    status_3xx: int = 0
    status_4xx: int = 0
    status_5xx: int = 0
    histogram: Histogram = field(default_factory=Histogram)

    def add(self, total_ms: float, status_code: int, success: bool) -> None:
        if self.count == 0:
            self.min_ms = total_ms
            self.max_ms = total_ms
        else:
            self.min_ms = min(self.min_ms, total_ms)
            self.max_ms = max(self.max_ms, total_ms)
        self.count += 1
        self.sum_ms += total_ms
        self.success_count += 1 if success else 0
        self.error_count += 0 if success else 1
        self.histogram.add(total_ms)
        if 200 <= status_code < 300:
            self.status_2xx += 1
        elif 300 <= status_code < 400:
            self.status_3xx += 1
        elif 400 <= status_code < 500:
            self.status_4xx += 1
        elif 500 <= status_code < 600:
            self.status_5xx += 1


def _outcome_fields(record: SdkRecord) -> tuple[bool, str | None, str | None]:
    if record.status_code >= 500:
        return False, "http_5xx", record.error_message or f"Real-traffic response {record.status_code}"
    if record.status_code >= 400:
        return False, "http_4xx", record.error_message or f"Real-traffic response {record.status_code}"
    if record.error_class:
        return False, "app_error", record.error_message or record.error_class
    return True, None, None


async def _get_or_create_realtime_endpoint(
    session: AsyncSession,
    project: Project,
    project_endpoints: dict[tuple[str, str], Endpoint],
    record: SdkRecord,
    route: str,
    client_language: str,
    client_name: str,
) -> Endpoint:
    match_path = route.rstrip("/") or "/"
    key = (record.method, match_path)
    existing = project_endpoints.get(key)
    if existing is not None:
        if existing.deleted_at is not None:
            existing.deleted_at = None
            existing.health_state = "unknown"
        return existing
    service = await ensure_service(session, project, project.name)
    group = await ensure_group(session, service, "real_traffic")
    endpoint = Endpoint(
        project_id=project.id,
        service_id=service.id,
        group_id=group.id,
        method=record.method,
        path=route,
        name=None,
        description=f"Discovered from real traffic reported by {client_name}",
        source_origin=REAL_TRAFFIC_SOURCE,
        framework=client_language,
        confidence="high",
        tags=["real_traffic", client_language],
        parameters=[],
        related_tables=[],
        is_manual=False,
        health_state="unknown",
    )
    session.add(endpoint)
    await session.flush()
    session.add(EndpointConfig(endpoint_id=endpoint.id, is_paused=True, next_run_at=None))
    await session.flush()
    project_endpoints[key] = endpoint
    return endpoint


async def _upsert_sdk_client(
    session: AsyncSession, project_id: UUID, payload: BatchPayload, now: datetime, settings: Settings
) -> SdkClient:
    info = payload.client
    client = (
        await session.execute(
            select(SdkClient).where(
                SdkClient.project_id == project_id,
                SdkClient.name == info.app_name,
                SdkClient.language == info.language,
            )
        )
    ).scalar_one_or_none()
    if client is None:
        from apimon.core.licensing import enforce_limit

        await enforce_limit(session, settings, "sdk_apps")
        client = SdkClient(project_id=project_id, name=info.app_name, language=info.language, last_seen_at=now)
        session.add(client)
    client.framework = info.framework or client.framework
    client.sdk_version = info.sdk_version or client.sdk_version
    client.sampling_rate = info.sampling_rate
    client.last_seen_at = now
    if not payload.records:
        client.last_heartbeat_at = now
    await session.flush()
    return client


async def process_sdk_batch(
    session: AsyncSession,
    project: Project,
    payload: BatchPayload,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = ensure_utc(now) or utcnow()
    existing_receipt = (
        await session.execute(select(IngestBatchReceipt).where(IngestBatchReceipt.batch_id == payload.batch_id))
    ).scalar_one_or_none()
    if existing_receipt is not None:
        return {
            "accepted": 0,
            "duplicates": len(payload.records),
            "batch_id": payload.batch_id,
            "duplicate": True,
            "sdk_client_id": None,
        }
    client = await _upsert_sdk_client(session, project.id, payload, now, settings)

    existing_endpoints = list(
        (await session.execute(select(Endpoint).where(Endpoint.project_id == project.id))).scalars().all()
    )
    endpoint_map: dict[tuple[str, str], Endpoint] = {}
    for endpoint in existing_endpoints:
        endpoint_map[(endpoint.method.upper(), endpoint.path.rstrip("/") or "/")] = endpoint

    raw_rows: list[dict[str, Any]] = []
    accumulators: dict[tuple[UUID, str, datetime], RollupAccumulator] = {}

    for record in payload.records:
        route = normalize_sdk_route(record.route)
        endpoint = await _get_or_create_realtime_endpoint(
            session, project, endpoint_map, record, route, payload.client.language, payload.client.app_name
        )
        checked_at = ensure_utc(record.timestamp) or now
        if checked_at > now + timedelta(minutes=5):
            checked_at = now
        success, error_type, error_message = _outcome_fields(record)
        raw_rows.append(
            {
                "id": uuid4(),
                "endpoint_id": endpoint.id,
                "source": REAL_TRAFFIC_SOURCE,
                "checked_at": checked_at,
                "total_ms": float(record.duration_ms),
                "dns_ms": None,
                "connect_ms": None,
                "tls_ms": None,
                "ttfb_ms": None,
                "transfer_ms": None,
                "status_code": record.status_code,
                "response_size": record.response_size,
                "error_type": error_type,
                "error_message": error_message[:500] if error_message else None,
                "assertion_failures": [],
                "response_headers": {},
                "body_snippet": None,
                "request_method": record.method,
                "request_path": route,
                "client_app_id": client.id,
                "ssl_expires_at": None,
                "trace_id": record.trace_id,
                "in_maintenance": False,
                "created_at": now,
            }
        )
        for resolution in RESOLUTIONS:
            key = (endpoint.id, resolution, bucket_start(checked_at, resolution))
            accumulator = accumulators.get(key)
            if accumulator is None:
                accumulator = RollupAccumulator()
                accumulators[key] = accumulator
            accumulator.add(float(record.duration_ms), record.status_code, success)
        endpoint.last_status_code = record.status_code
        endpoint.last_latency_ms = float(record.duration_ms)
        endpoint.last_checked_at = checked_at

    for index in range(0, len(raw_rows), 1000):
        await session.execute(insert(CheckResult), raw_rows[index : index + 1000])

    for (endpoint_id, resolution, bucket), accumulator in accumulators.items():
        rollup = (
            await session.execute(
                select(MetricRollup).where(
                    MetricRollup.endpoint_id == endpoint_id,
                    MetricRollup.resolution == resolution,
                    MetricRollup.bucket_start == bucket,
                    MetricRollup.source == REAL_TRAFFIC_SOURCE,
                )
            )
        ).scalar_one_or_none()
        percentiles = accumulator.histogram.percentiles()
        avg_ms = round(accumulator.sum_ms / accumulator.count, 4) if accumulator.count else 0.0
        if rollup is None:
            session.add(
                MetricRollup(
                    endpoint_id=endpoint_id,
                    resolution=resolution,
                    bucket_start=bucket,
                    source=REAL_TRAFFIC_SOURCE,
                    count=accumulator.count,
                    success_count=accumulator.success_count,
                    error_count=accumulator.error_count,
                    min_ms=accumulator.min_ms,
                    max_ms=accumulator.max_ms,
                    avg_ms=avg_ms,
                    p50_ms=percentiles["p50_ms"],
                    p90_ms=percentiles["p90_ms"],
                    p95_ms=percentiles["p95_ms"],
                    p99_ms=percentiles["p99_ms"],
                    status_2xx=accumulator.status_2xx,
                    status_3xx=accumulator.status_3xx,
                    status_4xx=accumulator.status_4xx,
                    status_5xx=accumulator.status_5xx,
                    timeout_count=0,
                    network_error_count=0,
                    latency_histogram=accumulator.histogram.to_dict(),
                    updated_at=now,
                )
            )
        else:
            old_count = rollup.count
            new_count = old_count + accumulator.count
            rollup.avg_ms = round(((rollup.avg_ms * old_count) + accumulator.sum_ms) / new_count, 4) if new_count else 0.0
            rollup.min_ms = min(rollup.min_ms, accumulator.min_ms) if old_count else accumulator.min_ms
            rollup.max_ms = max(rollup.max_ms, accumulator.max_ms) if old_count else accumulator.max_ms
            rollup.count = new_count
            rollup.success_count += accumulator.success_count
            rollup.error_count += accumulator.error_count
            histogram = Histogram.merge([rollup.latency_histogram or {}, accumulator.histogram.to_dict()])
            rollup.latency_histogram = histogram.to_dict()
            merged_percentiles = histogram.percentiles()
            rollup.p50_ms = merged_percentiles["p50_ms"]
            rollup.p90_ms = merged_percentiles["p90_ms"]
            rollup.p95_ms = merged_percentiles["p95_ms"]
            rollup.p99_ms = merged_percentiles["p99_ms"]
            rollup.status_2xx += accumulator.status_2xx
            rollup.status_3xx += accumulator.status_3xx
            rollup.status_4xx += accumulator.status_4xx
            rollup.status_5xx += accumulator.status_5xx
            rollup.updated_at = now

    session.add(
        IngestBatchReceipt(
            batch_id=payload.batch_id,
            project_id=project.id,
            record_count=len(payload.records),
            status="accepted",
            received_at=now,
        )
    )
    await session.flush()
    return {
        "accepted": len(payload.records),
        "duplicates": 0,
        "batch_id": payload.batch_id,
        "duplicate": False,
        "sdk_client_id": str(client.id),
    }
