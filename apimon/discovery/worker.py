from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox
from apimon.core.time import ensure_utc, utcnow
from apimon.db.models import DiscoveryRun, Project
from apimon.discovery.runner import DiscoveryRunner
from apimon.discovery.scope import get_scope
from apimon.discovery.service import create_discovery_run

logger = logging.getLogger("apimon.discovery.worker")


class DiscoveryScheduleWorker:
    """Periodically re-discovers websites whose owners enabled scheduled re-scans."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        box: SecretBox | None,
        runner: DiscoveryRunner,
        event_bus: Any = None,
        *,
        poll_interval: float = 300.0,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.box = box
        self.runner = runner
        self.event_bus = event_bus
        self.poll_interval = poll_interval

    async def tick(self, now: datetime | None = None) -> list[UUID]:
        now = ensure_utc(now) or utcnow()
        scheduled: list[UUID] = []
        async with self.session_factory() as session:
            projects = list(
                (
                    await session.execute(
                        select(Project).where(Project.deleted_at.is_(None), Project.is_demo.is_(False))
                    )
                )
                .scalars()
                .all()
            )
            for project in projects:
                if not project.base_url:
                    continue
                scope = await get_scope(session, project, self.settings)
                if not scope.schedule_enabled or not scope.verified:
                    continue
                active = (
                    await session.execute(
                        select(DiscoveryRun.id).where(
                            DiscoveryRun.project_id == project.id,
                            DiscoveryRun.status.in_(["queued", "running"]),
                        )
                    )
                ).first()
                if active is not None:
                    continue
                latest = (
                    await session.execute(
                        select(DiscoveryRun)
                        .where(DiscoveryRun.project_id == project.id, DiscoveryRun.status == "completed")
                        .order_by(DiscoveryRun.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if latest is not None:
                    created = ensure_utc(latest.created_at) or now
                    if now - created < timedelta(hours=max(1, scope.schedule_interval_hours)):
                        continue
                try:
                    run = await create_discovery_run(
                        session,
                        project,
                        self.settings,
                        project.base_url,
                        trigger="schedule",
                    )
                except Exception:
                    logger.exception("Could not schedule URL discovery for project %s", project.id)
                    continue
                scheduled.append(run.id)
        for run_id in scheduled:
            self.runner.submit(run_id)
        if scheduled:
            logger.info("Scheduled %d URL discovery run(s)", len(scheduled))
        return scheduled

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        logger.info("Discovery schedule worker started")
        while not stop_event.is_set():
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Discovery schedule tick failed")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.poll_interval)
            except TimeoutError:
                continue
        logger.info("Discovery schedule worker stopped")
