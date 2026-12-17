from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from apimon.core.config import Settings
from apimon.core.time import utcnow
from apimon.db.engine import create_engine_and_session, init_db
from apimon.db.models import DiscoveryRun, Project
from apimon.discovery.scope import DiscoveryScope, save_scope
from apimon.discovery.service import create_discovery_run, recover_interrupted_discovery_runs
from apimon.discovery.worker import DiscoveryScheduleWorker


class FakeRunner:
    def __init__(self) -> None:
        self.submitted: list[Any] = []

    def submit(self, run_id: Any) -> None:
        self.submitted.append(run_id)


@pytest.mark.asyncio
async def test_discovery_schedule_worker_rescans_on_interval(tmp_path):
    settings = Settings(data_dir=tmp_path / "data", enable_background=False, test_mode=True)
    engine, session_factory = create_engine_and_session(settings)
    await init_db(engine)
    try:
        async with session_factory() as session:
            project = Project(name="Scheduled Site", base_url="https://scheduled.example")
            session.add(project)
            await session.flush()
            scope = DiscoveryScope(
                hosts=["scheduled.example"],
                verified=True,
                verification_token="token",
                schedule_enabled=True,
                schedule_interval_hours=12,
            )
            await save_scope(session, project.id, scope)
            await session.commit()

        runner = FakeRunner()
        worker = DiscoveryScheduleWorker(session_factory, settings, None, runner, None)  # type: ignore[arg-type]

        first = await worker.tick(now=utcnow())
        assert len(first) == 1
        assert runner.submitted == first
        async with session_factory() as session:
            run = await session.get(DiscoveryRun, first[0])
            assert run is not None
            assert run.status == "queued"
            assert (run.stats or {}).get("trigger") == "schedule"
            assert run.start_url == "https://scheduled.example/"

        # While the first run is still active, no additional run is queued.
        assert await worker.tick(now=utcnow()) == []

        # Once the latest completed run is older than the interval, the worker schedules another.
        async with session_factory() as session:
            run = await session.get(DiscoveryRun, first[0])
            assert run is not None
            run.status = "completed"
            run.created_at = utcnow() - timedelta(hours=13)
            await session.commit()
        second = await worker.tick(now=utcnow())
        assert len(second) == 1
        assert second[0] != first[0]
        assert len(runner.submitted) == 2
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_recover_interrupted_discovery_runs(tmp_path):
    settings = Settings(data_dir=tmp_path / "data", enable_background=False, test_mode=True)
    engine, session_factory = create_engine_and_session(settings)
    await init_db(engine)
    try:
        async with session_factory() as session:
            project = Project(name="Interrupted Site", base_url="https://interrupted.example")
            session.add(project)
            await session.flush()
            run = DiscoveryRun(
                project_id=project.id,
                start_url="https://interrupted.example/",
                base_url="https://interrupted.example",
                mode="auto",
                status="running",
                stats={"progress": {"stage": "browser", "percent": 52, "message": "Rendering pages"}},
            )
            session.add(run)
            await session.commit()
            run_id = run.id
        assert await recover_interrupted_discovery_runs(session_factory) == 1
        async with session_factory() as session:
            stored = await session.get(DiscoveryRun, run_id)
            assert stored is not None
            assert stored.status == "failed"
            assert "interrupted" in (stored.error or "")
            assert stored.finished_at is not None
            assert stored.stats["progress"]["stage"] == "failed"
        assert await recover_interrupted_discovery_runs(session_factory) == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_discovery_schedule_worker_skips_disabled_or_unverified(tmp_path):
    settings = Settings(data_dir=tmp_path / "data", enable_background=False, test_mode=False)
    engine, session_factory = create_engine_and_session(settings)
    await init_db(engine)
    try:
        async with session_factory() as session:
            project = Project(name="Unverified Site", base_url="https://unverified.example")
            session.add(project)
            await session.flush()
            scope = DiscoveryScope(
                hosts=["unverified.example"],
                verified=False,
                verification_token="token",
                schedule_enabled=True,
                schedule_interval_hours=6,
            )
            await save_scope(session, project.id, scope)
            await session.commit()
            # A manual run also never schedules anything automatically in the test below.
            await create_discovery_run(
                session,
                project,
                settings,
                "https://unverified.example",
                mode="static",
                trigger="manual",
            )
        runner = FakeRunner()
        worker = DiscoveryScheduleWorker(session_factory, settings, None, runner, None)  # type: ignore[arg-type]
        assert await worker.tick(now=utcnow()) == []
        assert runner.submitted == []
    finally:
        await engine.dispose()
