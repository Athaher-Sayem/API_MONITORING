from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.errors import AppError
from apimon.core.time import ensure_utc, isoformat, utcnow
from apimon.db.models import Endpoint, MetricRollup
from apimon.monitor.histogram import Histogram

RANGE_PRESETS: dict[str, timedelta] = {
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}
RESOLUTIONS = {"1m", "1h", "1d"}


def parse_range(
    range_key: str = "24h",
    start: str | None = None,
    end: str | None = None,
    *,
    now: datetime | None = None,
) -> tuple[datetime, datetime]:
    now = ensure_utc(now) or utcnow()
    if range_key == "custom":
        if not start or not end:
            raise AppError("invalid_range", "Custom ranges require start and end timestamps", status_code=422)
        try:
            start_dt = ensure_utc(datetime.fromisoformat(start.replace("Z", "+00:00")))
            end_dt = ensure_utc(datetime.fromisoformat(end.replace("Z", "+00:00")))
        except ValueError as exc:
            raise AppError("invalid_range", "start and end must be ISO-8601 timestamps", status_code=422) from exc
        if start_dt is None or end_dt is None or start_dt >= end_dt:
            raise AppError("invalid_range", "start must be before end", status_code=422)
        if end_dt - start_dt > timedelta(days=366):
            raise AppError("invalid_range", "Range cannot exceed 366 days", status_code=422)
        return start_dt, end_dt
    if range_key not in RANGE_PRESETS:
        raise AppError(
            "invalid_range",
            f"Unknown range {range_key!r}. Use one of {', '.join(RANGE_PRESETS)} or custom.",
            status_code=422,
        )
    return now - RANGE_PRESETS[range_key], now


def choose_resolution(start: datetime, end: datetime, requested: str = "auto") -> str:
    if requested in RESOLUTIONS:
        return requested
    if requested != "auto":
        raise AppError("invalid_resolution", "resolution must be auto, 1m, 1h, or 1d", status_code=422)
    span = end - start
    if span <= timedelta(hours=6):
        return "1m"
    if span <= timedelta(hours=48):
        return "1h"
    return "1d"


def _empty_bucket(key: datetime) -> dict[str, Any]:
    return {
        "bucket": key,
        "count": 0,
        "success_count": 0,
        "error_count": 0,
        "min_ms": 0.0,
        "max_ms": 0.0,
        "avg_weighted": 0.0,
        "histogram": Histogram(),
        "status_2xx": 0,
        "status_3xx": 0,
        "status_4xx": 0,
        "status_5xx": 0,
        "timeout_count": 0,
        "network_error_count": 0,
    }


def aggregate_rollups(rows: list[MetricRollup]) -> list[dict[str, Any]]:
    buckets: dict[datetime, dict[str, Any]] = {}
    for row in rows:
        key = ensure_utc(row.bucket_start)
        if key is None:
            continue
        bucket = buckets.setdefault(key, _empty_bucket(key))
        count = int(row.count or 0)
        if count <= 0:
            continue
        previous_count = bucket["count"]
        bucket["count"] = previous_count + count
        bucket["success_count"] += int(row.success_count or 0)
        bucket["error_count"] += int(row.error_count or 0)
        bucket["avg_weighted"] += float(row.avg_ms or 0.0) * count
        if previous_count == 0:
            bucket["min_ms"] = float(row.min_ms or 0.0)
            bucket["max_ms"] = float(row.max_ms or 0.0)
        else:
            bucket["min_ms"] = min(bucket["min_ms"], float(row.min_ms or 0.0))
            bucket["max_ms"] = max(bucket["max_ms"], float(row.max_ms or 0.0))
        bucket["histogram"].merge_counts(row.latency_histogram or {})
        bucket["status_2xx"] += int(row.status_2xx or 0)
        bucket["status_3xx"] += int(row.status_3xx or 0)
        bucket["status_4xx"] += int(row.status_4xx or 0)
        bucket["status_5xx"] += int(row.status_5xx or 0)
        bucket["timeout_count"] += int(row.timeout_count or 0)
        bucket["network_error_count"] += int(row.network_error_count or 0)

    series: list[dict[str, Any]] = []
    for key in sorted(buckets):
        bucket = buckets[key]
        count = bucket["count"]
        histogram: Histogram = bucket["histogram"]
        percentiles = histogram.percentiles() if count else {"p50_ms": 0.0, "p90_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0}
        series.append(
            {
                "timestamp": isoformat(key),
                "count": count,
                "success_count": bucket["success_count"],
                "error_count": bucket["error_count"],
                "min_ms": round(bucket["min_ms"], 3),
                "max_ms": round(bucket["max_ms"], 3),
                "avg_ms": round(bucket["avg_weighted"] / count, 3) if count else 0.0,
                **percentiles,
                "status_2xx": bucket["status_2xx"],
                "status_3xx": bucket["status_3xx"],
                "status_4xx": bucket["status_4xx"],
                "status_5xx": bucket["status_5xx"],
                "timeout_count": bucket["timeout_count"],
                "network_error_count": bucket["network_error_count"],
            }
        )
    return series


def apdex_from_histogram(histogram: Histogram, threshold_ms: float = 500.0) -> float:
    total = histogram.total()
    if total == 0:
        return 1.0
    satisfied = 0
    tolerating = 0
    from apimon.monitor.histogram import bucket_midpoint

    for index, count in histogram.buckets.items():
        midpoint = bucket_midpoint(index)
        if midpoint <= threshold_ms:
            satisfied += count
        elif midpoint <= threshold_ms * 4:
            tolerating += count
    return round((satisfied + 0.5 * tolerating) / total, 4)


def summarize_rollups(rows: list[MetricRollup], *, apdex_threshold_ms: float = 500.0) -> dict[str, Any]:
    count = success_count = error_count = 0
    weighted_avg = 0.0
    min_ms: float | None = None
    max_ms: float | None = None
    histogram = Histogram()
    status_2xx = status_3xx = status_4xx = status_5xx = timeout_count = network_error_count = 0
    for row in rows:
        n = int(row.count or 0)
        if n <= 0:
            continue
        count += n
        success_count += int(row.success_count or 0)
        error_count += int(row.error_count or 0)
        weighted_avg += float(row.avg_ms or 0.0) * n
        row_min = float(row.min_ms or 0.0)
        row_max = float(row.max_ms or 0.0)
        min_ms = row_min if min_ms is None else min(min_ms, row_min)
        max_ms = row_max if max_ms is None else max(max_ms, row_max)
        histogram.merge_counts(row.latency_histogram or {})
        status_2xx += int(row.status_2xx or 0)
        status_3xx += int(row.status_3xx or 0)
        status_4xx += int(row.status_4xx or 0)
        status_5xx += int(row.status_5xx or 0)
        timeout_count += int(row.timeout_count or 0)
        network_error_count += int(row.network_error_count or 0)
    percentiles = histogram.percentiles() if count else {"p50_ms": 0.0, "p90_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0}
    return {
        "count": count,
        "success_count": success_count,
        "error_count": error_count,
        "error_rate": round((error_count / count) * 100.0, 3) if count else 0.0,
        "uptime_percent": round((success_count / count) * 100.0, 4) if count else 100.0,
        "avg_ms": round(weighted_avg / count, 3) if count else 0.0,
        "min_ms": round(min_ms, 3) if min_ms is not None else 0.0,
        "max_ms": round(max_ms, 3) if max_ms is not None else 0.0,
        **percentiles,
        "status_2xx": status_2xx,
        "status_3xx": status_3xx,
        "status_4xx": status_4xx,
        "status_5xx": status_5xx,
        "timeout_count": timeout_count,
        "network_error_count": network_error_count,
        "apdex": apdex_from_histogram(histogram, apdex_threshold_ms) if count else 1.0,
    }


def detect_anomaly(rows: list[MetricRollup], factor: float = 2.0) -> bool:
    """Compare the latest bucket's p95 against the average of earlier buckets."""
    ordered = sorted(
        [row for row in rows if int(row.count or 0) > 0], key=lambda r: ensure_utc(r.bucket_start) or utcnow()
    )
    if len(ordered) < 3:
        return False
    latest = ordered[-1]
    baseline_rows = ordered[:-1]
    baseline = sum(float(r.p95_ms or 0.0) for r in baseline_rows) / len(baseline_rows)
    return bool(baseline > 0 and float(latest.p95_ms or 0.0) > baseline * factor)


async def fetch_rollups(
    session: AsyncSession,
    *,
    project_id: UUID,
    start: datetime,
    end: datetime,
    resolution: str,
    endpoint_id: UUID | None = None,
    source: str | None = None,
) -> list[MetricRollup]:
    stmt = (
        select(MetricRollup)
        .join(Endpoint, Endpoint.id == MetricRollup.endpoint_id)
        .where(
            Endpoint.project_id == project_id,
            Endpoint.deleted_at.is_(None),
            MetricRollup.resolution == resolution,
            MetricRollup.bucket_start >= start,
            MetricRollup.bucket_start < end,
        )
    )
    if endpoint_id is not None:
        stmt = stmt.where(MetricRollup.endpoint_id == endpoint_id)
    if source:
        stmt = stmt.where(MetricRollup.source == source)
    return list((await session.execute(stmt.order_by(MetricRollup.bucket_start.asc()))).scalars().all())


def delta_percent(current: float, previous: float) -> float | None:
    if previous == 0:
        return 0.0 if current == 0 else None
    return round(((current - previous) / previous) * 100.0, 2)
