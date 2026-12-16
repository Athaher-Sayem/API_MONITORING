from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.time import ensure_utc, utcnow
from apimon.db.models import CheckResult, Endpoint, MetricRollup
from apimon.monitor.histogram import Histogram
from apimon.monitor.runner import CheckOutcome

RESOLUTIONS = ("1m", "1h", "1d")
NETWORK_ERROR_TYPES = {
    "dns_failure",
    "connection_refused",
    "connection_error",
    "tls_error",
    "invalid_response",
    "network_error",
    "blocked_ssrf",
}
DEFAULT_RETENTION = {"raw_days": 14, "rollup_1m_days": 30, "rollup_1h_days": 180, "rollup_1d_days": 730}


def bucket_start(value: datetime, resolution: str) -> datetime:
    value = ensure_utc(value) or utcnow()
    if resolution == "1m":
        return value.replace(second=0, microsecond=0)
    if resolution == "1h":
        return value.replace(minute=0, second=0, microsecond=0)
    return value.replace(hour=0, minute=0, second=0, microsecond=0)


async def store_check_result(
    session: AsyncSession,
    endpoint_id: UUID,
    outcome: CheckOutcome,
    *,
    source: str = "active",
    checked_at: datetime | None = None,
    request_method: str = "GET",
    request_path: str | None = None,
    client_app_id: UUID | None = None,
    trace_id: str | None = None,
    endpoint: Endpoint | None = None,
    in_maintenance: bool = False,
) -> CheckResult:
    checked_at = ensure_utc(checked_at) or utcnow()
    result = CheckResult(
        endpoint_id=endpoint_id,
        source=source,
        checked_at=checked_at,
        total_ms=outcome.total_ms,
        dns_ms=outcome.dns_ms,
        connect_ms=outcome.connect_ms,
        tls_ms=outcome.tls_ms,
        ttfb_ms=outcome.ttfb_ms,
        transfer_ms=outcome.transfer_ms,
        status_code=outcome.status_code,
        response_size=outcome.response_size,
        error_type=outcome.error_type,
        error_message=outcome.error_message,
        assertion_failures=list(outcome.assertion_failures),
        response_headers=outcome.response_headers,
        body_snippet=outcome.body_snippet,
        request_method=request_method,
        request_path=request_path,
        client_app_id=client_app_id,
        ssl_expires_at=outcome.ssl_expires_at,
        trace_id=trace_id,
        in_maintenance=in_maintenance,
    )
    session.add(result)
    await session.flush()
    if in_maintenance:
        # Maintenance time is visible in history but excluded from uptime/rollups and alerting.
        return result

    success = bool(outcome.success)
    histogram_add = Histogram()
    histogram_add.add(outcome.total_ms)
    for resolution in RESOLUTIONS:
        bucket = bucket_start(checked_at, resolution)
        rollup = (
            await session.execute(
                select(MetricRollup).where(
                    MetricRollup.endpoint_id == endpoint_id,
                    MetricRollup.resolution == resolution,
                    MetricRollup.bucket_start == bucket,
                    MetricRollup.source == source,
                )
            )
        ).scalar_one_or_none()
        if rollup is None:
            rollup = MetricRollup(
                endpoint_id=endpoint_id,
                resolution=resolution,
                bucket_start=bucket,
                source=source,
                count=0,
                success_count=0,
                error_count=0,
                min_ms=outcome.total_ms,
                avg_ms=0.0,
                p50_ms=0.0,
                p90_ms=0.0,
                p95_ms=0.0,
                p99_ms=0.0,
                max_ms=outcome.total_ms,
                status_2xx=0,
                status_3xx=0,
                status_4xx=0,
                status_5xx=0,
                timeout_count=0,
                network_error_count=0,
                latency_histogram={},
            )
            session.add(rollup)
        old_count = rollup.count
        new_count = old_count + 1
        rollup.count = new_count
        rollup.success_count += 1 if success else 0
        rollup.error_count += 0 if success else 1
        rollup.min_ms = min(rollup.min_ms if old_count else outcome.total_ms, outcome.total_ms)
        rollup.max_ms = max(rollup.max_ms if old_count else outcome.total_ms, outcome.total_ms)
        rollup.avg_ms = round(((rollup.avg_ms * old_count) + outcome.total_ms) / new_count, 4)
        histogram = Histogram.merge([rollup.latency_histogram or {}, histogram_add.to_dict()])
        rollup.latency_histogram = histogram.to_dict()
        percentiles = histogram.percentiles()
        rollup.p50_ms = percentiles["p50_ms"]
        rollup.p90_ms = percentiles["p90_ms"]
        rollup.p95_ms = percentiles["p95_ms"]
        rollup.p99_ms = percentiles["p99_ms"]
        code = outcome.status_code
        if code is not None:
            if 200 <= code < 300:
                rollup.status_2xx += 1
            elif 300 <= code < 400:
                rollup.status_3xx += 1
            elif 400 <= code < 500:
                rollup.status_4xx += 1
            elif 500 <= code < 600:
                rollup.status_5xx += 1
        if outcome.error_type == "timeout":
            rollup.timeout_count += 1
        elif outcome.error_type in NETWORK_ERROR_TYPES:
            rollup.network_error_count += 1
        rollup.updated_at = utcnow()
        await session.flush()

    if endpoint is not None:
        apply_basic_health(endpoint, outcome, checked_at)
    return result



def apply_basic_health(endpoint: Endpoint, outcome: CheckOutcome, checked_at: datetime) -> None:
    """Baseline health update; Phase 4 incident engine applies N/M thresholds on top."""
    endpoint.last_status_code = outcome.status_code
    endpoint.last_latency_ms = outcome.total_ms
    endpoint.last_checked_at = checked_at
    if outcome.success:
        endpoint.consecutive_successes += 1
        endpoint.consecutive_failures = 0
        endpoint.health_state = "degraded" if outcome.latency_exceeded else "healthy"
    else:
        endpoint.consecutive_failures += 1
        endpoint.consecutive_successes = 0
        endpoint.health_state = "down"


async def prune_retention(
    session: AsyncSession,
    policy: dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    policy = {**DEFAULT_RETENTION, **(policy or {})}
    now = ensure_utc(now) or utcnow()
    result = await session.execute(
        delete(CheckResult)
        .where(CheckResult.checked_at < now - timedelta(days=int(policy["raw_days"])))
        .execution_options(synchronize_session=False)
    )
    counts = {"check_results": int(getattr(result, "rowcount", 0) or 0)}
    for resolution, key in (("1m", "rollup_1m_days"), ("1h", "rollup_1h_days"), ("1d", "rollup_1d_days")):
        deleted = await session.execute(
            delete(MetricRollup)
            .where(
                MetricRollup.resolution == resolution,
                MetricRollup.bucket_start < now - timedelta(days=int(policy[key])),
            )
            .execution_options(synchronize_session=False)
        )
        counts[f"rollups_{resolution}"] = int(getattr(deleted, "rowcount", 0) or 0)
    await session.flush()
    return counts


def serialize_result(result: CheckResult) -> dict[str, Any]:
    from apimon.core.time import isoformat

    return {
        "id": str(result.id),
        "endpoint_id": str(result.endpoint_id),
        "source": result.source,
        "checked_at": isoformat(result.checked_at),
        "total_ms": result.total_ms,
        "timings": {
            "dns_ms": result.dns_ms,
            "connect_ms": result.connect_ms,
            "tls_ms": result.tls_ms,
            "ttfb_ms": result.ttfb_ms,
            "transfer_ms": result.transfer_ms,
        },
        "status_code": result.status_code,
        "response_size": result.response_size,
        "error_type": result.error_type,
        "error_message": result.error_message,
        "assertion_failures": result.assertion_failures,
        "response_headers": result.response_headers,
        "body_snippet": result.body_snippet,
        "request_method": result.request_method,
        "request_path": result.request_path,
        "client_app_id": str(result.client_app_id) if result.client_app_id else None,
        "ssl_expires_at": isoformat(result.ssl_expires_at),
        "trace_id": result.trace_id,
        "in_maintenance": result.in_maintenance,
    }
