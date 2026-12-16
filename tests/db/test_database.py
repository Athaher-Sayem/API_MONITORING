from pathlib import Path

import pytest
from sqlalchemy import inspect, text

from apimon.core.config import Settings
from apimon.db.engine import create_engine_and_session, init_db


@pytest.mark.asyncio
async def test_init_db_creates_all_core_tables_and_wal(tmp_path: Path):
    settings = Settings(data_dir=tmp_path, secret_key=None)
    engine, _ = create_engine_and_session(settings)
    await init_db(engine)
    async with engine.connect() as conn:
        mode = (await conn.execute(text("PRAGMA journal_mode"))).scalar()
        tables = await conn.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names())
    await engine.dispose()
    assert mode.lower() == "wal"
    expected = {
        "users",
        "sessions",
        "projects",
        "services",
        "groups",
        "endpoints",
        "endpoint_configs",
        "check_results",
        "metric_rollups",
        "incidents",
        "incident_endpoints",
        "incident_events",
        "incident_notes",
        "alert_rules",
        "alert_channels",
        "alert_deliveries",
        "maintenance_windows",
        "scan_runs",
        "scan_diffs",
        "api_keys",
        "settings",
        "audit_log",
        "license_state",
        "saved_views",
        "sdk_clients",
        "ingest_batch_receipts",
        "report_schedules",
    }
    assert expected <= set(tables)


@pytest.mark.asyncio
async def test_repository_soft_delete_keeps_record(tmp_path: Path):
    settings = Settings(data_dir=tmp_path, secret_key=None)
    engine, session_factory = create_engine_and_session(settings)
    await init_db(engine)
    from apimon.db.repositories import ProjectRepository

    async with session_factory() as session:
        repo = ProjectRepository(session)
        project = await repo.create(name="Orders", repo_url="https://github.com/acme/orders")
        await repo.soft_delete(project.id)
        assert await repo.get(project.id) is None
        raw = await repo.get(project.id, include_deleted=True)
        assert raw is not None and raw.deleted_at is not None
    await engine.dispose()
