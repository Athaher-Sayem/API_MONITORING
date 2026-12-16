from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select

from apimon.core.config import Settings
from apimon.core.time import utcnow
from apimon.db.engine import create_engine_and_session, init_db
from apimon.db.models import CheckResult, Endpoint, EndpointConfig, MetricRollup, Project, Service
from apimon.monitor.histogram import Histogram
from apimon.monitor.results import (
    CheckOutcome,
    prune_retention,
    store_check_result,
)


def test_histogram_merges_and_approximates_percentiles():
    h = Histogram()
    for ms in [10, 20, 30, 40, 50, 100, 200, 400, 800, 1600]:
        h.add(ms)
    h2 = Histogram()
    for ms in [15, 25, 35, 120, 240]:
        h2.add(ms)
    merged = Histogram.merge([h.to_dict(), h2.to_dict()])
    percentiles = merged.percentiles()
    assert 45 <= percentiles["p50_ms"] <= 55
    assert 1400 <= percentiles["p95_ms"] <= 1800
    assert 1500 <= percentiles["p99_ms"] <= 1800
    assert merged.total() == 15


def _outcome(ms: float, status: int | None = 200, error_type: str | None = None) -> CheckOutcome:
    return CheckOutcome(
        total_ms=ms,
        dns_ms=1,
        connect_ms=2,
        tls_ms=None,
        ttfb_ms=ms - 3,
        transfer_ms=1,
        status_code=status,
        response_size=10,
        error_type=error_type,
        error_message=None,
        assertion_failures=[],
        response_headers={},
        body_snippet=None,
        success=error_type is None and status == 200,
    )


@pytest.mark.asyncio
async def test_store_result_updates_raw_and_all_rollups(tmp_path: Path):
    settings = Settings(data_dir=tmp_path, secret_key=None)
    engine, sf = create_engine_and_session(settings)
    await init_db(engine)
    now = utcnow().replace(second=10, microsecond=0)
    async with sf() as session:
        project = Project(name="P", webhook_secret_encrypted="x")
        session.add(project)
        await session.flush()
        service = Service(project_id=project.id, name="P")
        session.add(service)
        await session.flush()
        endpoint = Endpoint(project_id=project.id, service_id=service.id, method="GET", path="/x", confidence="high")
        session.add(endpoint)
        await session.flush()
        config = EndpointConfig(endpoint_id=endpoint.id, is_paused=False)
        session.add(config)
        await session.flush()

        results = [
            _outcome(100, 200),
            _outcome(300, 500, "unexpected_status"),
            _outcome(50, 200),
            _outcome(120, None, "timeout"),
        ]
        for i, outcome in enumerate(results):
            await store_check_result(session, endpoint.id, outcome, checked_at=now + timedelta(seconds=i * 5))
        await session.commit()

        raw_count = (await session.execute(select(func.count()).select_from(CheckResult))).scalar_one()
        assert raw_count == 4
        rollups = (await session.execute(select(MetricRollup))).scalars().all()
        assert {r.resolution for r in rollups} == {"1m", "1h", "1d"}
        for rollup in rollups:
            assert rollup.count == 4
            assert rollup.success_count == 2
            assert rollup.error_count == 2
            assert rollup.status_5xx == 1
            assert rollup.timeout_count == 1
            assert rollup.min_ms == 50
            assert rollup.max_ms == 300
            assert 50 <= rollup.p50_ms <= 150
        one_min = next(r for r in rollups if r.resolution == "1m")
        one_hour = next(r for r in rollups if r.resolution == "1h")
        from apimon.core.time import ensure_utc

        assert ensure_utc(one_min.bucket_start).replace(second=0, microsecond=0) == now.replace(second=0, microsecond=0)
        assert one_hour.bucket_start.minute == 0
        assert one_hour.bucket_start.second == 0

        # Retention pruning
        old = now - timedelta(days=400)
        await store_check_result(session, endpoint.id, _outcome(75, 200), checked_at=old)
        await session.commit()
        policy = {"raw_days": 14, "rollup_1m_days": 30, "rollup_1h_days": 180, "rollup_1d_days": 730}
        pruned = await prune_retention(session, policy, now=now)
        await session.commit()
        assert pruned["check_results"] == 1
        remaining_raw = (await session.execute(select(func.count()).select_from(CheckResult))).scalar_one()
        assert remaining_raw == 4
        remaining_1m = (
            await session.execute(select(MetricRollup).where(MetricRollup.resolution == "1m"))
        ).scalars().all()
        assert all(ensure_utc(r.bucket_start) >= now - timedelta(days=30) for r in remaining_1m)
    await engine.dispose()
