import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from apimon.core.config import Settings
from apimon.core.time import ensure_utc, utcnow
from apimon.db.engine import create_engine_and_session, init_db
from apimon.db.models import Endpoint, EndpointConfig, Project, Service
from apimon.monitor.scheduler import Scheduler


async def _seed(session, count: int, due_offset_seconds: int = -5, non_safe_unacked: bool = False):
    project = Project(name="P", base_url="http://127.0.0.1:9", webhook_secret_encrypted="x")
    session.add(project)
    await session.flush()
    service = Service(project_id=project.id, name="P")
    session.add(service)
    await session.flush()
    endpoints = []
    for i in range(count):
        method = "POST" if (non_safe_unacked and i == 0) else "GET"
        endpoint = Endpoint(
            project_id=project.id,
            service_id=service.id,
            method=method,
            path=f"/e{i}",
            confidence="high",
            health_state="unknown",
        )
        session.add(endpoint)
        await session.flush()
        config = EndpointConfig(
            endpoint_id=endpoint.id,
            is_paused=False,
            interval_s=60,
            next_run_at=utcnow() + timedelta(seconds=due_offset_seconds),
            safety_acknowledged=not (non_safe_unacked and i == 0),
        )
        session.add(config)
        endpoints.append(endpoint)
    await session.commit()
    return endpoints


@pytest.mark.asyncio
async def test_tick_runs_due_checks_respects_limits_and_reschedules(tmp_path: Path):
    settings = Settings(data_dir=tmp_path, secret_key=None)
    engine, sf = create_engine_and_session(settings)
    await init_db(engine)
    async with sf() as session:
        await _seed(session, 8)

    active = 0
    max_active = 0
    calls: list = []

    async def fake_runner(endpoint_id):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        calls.append(endpoint_id)
        await asyncio.sleep(0.03)
        active -= 1
        return {"ok": True}

    scheduler = Scheduler(sf, settings, check_runner=fake_runner, global_limit=3, per_host_limit=3)
    results = await scheduler.tick()
    assert len(results) == 8
    assert len(calls) == 8
    assert max_active <= 3

    async with sf() as session:
        configs = (await session.execute(select(EndpointConfig))).scalars().all()
        now = utcnow()
        for config in configs:
            next_run = ensure_utc(config.next_run_at)
            assert next_run is not None and next_run > now - timedelta(seconds=1)
            assert config.last_run_at is not None

    # Nothing is due immediately after rescheduling.
    results_again = await scheduler.tick()
    assert results_again == []
    await engine.dispose()


@pytest.mark.asyncio
async def test_tick_skips_paused_and_unacknowledged_write_endpoints(tmp_path: Path):
    settings = Settings(data_dir=tmp_path, secret_key=None)
    engine, sf = create_engine_and_session(settings)
    await init_db(engine)
    async with sf() as session:
        await _seed(session, 3, non_safe_unacked=True)
        configs = (await session.execute(select(EndpointConfig))).scalars().all()
        configs[1].is_paused = True
        configs[1].next_run_at = utcnow() - timedelta(seconds=30)
        await session.commit()

    async def fake_runner(endpoint_id):
        return {"id": str(endpoint_id)}

    scheduler = Scheduler(sf, settings, check_runner=fake_runner, global_limit=5, per_host_limit=5)
    results = await scheduler.tick()
    # Only endpoints[2] is safe, unpaused and acknowledged.
    assert len(results) == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_catch_up_after_downtime_schedules_from_now(tmp_path: Path):
    settings = Settings(data_dir=tmp_path, secret_key=None)
    engine, sf = create_engine_and_session(settings)
    await init_db(engine)
    async with sf() as session:
        await _seed(session, 1, due_offset_seconds=-3600)

    async def fake_runner(endpoint_id):
        return None

    scheduler = Scheduler(sf, settings, check_runner=fake_runner, global_limit=2, per_host_limit=2)
    results = await scheduler.tick()
    assert len(results) == 1
    async with sf() as session:
        config = (await session.execute(select(EndpointConfig))).scalar_one()
        assert ensure_utc(config.next_run_at) > utcnow() + timedelta(seconds=30)
    await engine.dispose()
