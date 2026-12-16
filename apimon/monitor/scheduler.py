from __future__ import annotations

import asyncio
import logging
import random
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox
from apimon.core.time import utcnow
from apimon.db.models import Endpoint, EndpointConfig, Project, Service

logger = logging.getLogger("apimon.monitor.scheduler")

CheckRunner = Callable[[UUID], Awaitable[Any]]


class Scheduler:
    """Embedded database-backed scheduler loop.

    One process owns the scheduler. Each tick claims due endpoint configs by advancing
    their next_run_at before dispatching checks, then runs them with global and per-host
    concurrency limits. Downtime is handled by running the endpoint once after restart
    and rescheduling from the current time (catch-up without a thundering herd).
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        check_runner: CheckRunner | None = None,
        global_limit: int = 20,
        per_host_limit: int = 4,
        poll_interval: float = 1.0,
        batch_size: int = 200,
        rng: random.Random | None = None,
        secret_box: SecretBox | None = None,
        event_bus: Any = None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.check_runner = check_runner
        self.global_limit = max(1, global_limit)
        self.per_host_limit = max(1, per_host_limit)
        self.poll_interval = poll_interval
        self.batch_size = batch_size
        self.rng = rng or random.Random()
        self.secret_box = secret_box
        self.event_bus = event_bus
        self._semaphores: dict[str, asyncio.Semaphore] = {}

    async def _default_runner(self, endpoint_id: UUID) -> Any:
        from apimon.monitor.service import run_endpoint_check_by_id

        return await run_endpoint_check_by_id(
            self.session_factory,
            endpoint_id,
            self.settings,
            self.secret_box,
            event_bus=self.event_bus,
        )

    @staticmethod
    def _host_key(config: EndpointConfig, endpoint: Endpoint, project: Project, service: Service | None) -> str:
        url = config.url_override
        if not url:
            base = (project.base_url or (service.base_url if service else None) or "").rstrip("/")
            path = re.sub(r"\{[^}]+\}", "1", endpoint.path)
            url = base + path if base else ""
        if url.startswith(("http://", "https://")):
            return urlsplit(url).hostname or "default"
        return "default"

    async def tick(self, now: datetime | None = None) -> list[Any]:
        now = now or utcnow()
        jobs: list[tuple[UUID, str]] = []
        async with self.session_factory() as session:
            stmt = (
                select(EndpointConfig, Endpoint, Project, Service)
                .join(Endpoint, Endpoint.id == EndpointConfig.endpoint_id)
                .join(Project, Project.id == Endpoint.project_id)
                .join(Service, Service.id == Endpoint.service_id, isouter=True)
                .where(
                    EndpointConfig.is_paused.is_(False),
                    EndpointConfig.next_run_at.is_not(None),
                    EndpointConfig.next_run_at <= now,
                    Endpoint.deleted_at.is_(None),
                    Project.deleted_at.is_(None),
                )
                .order_by(EndpointConfig.next_run_at.asc())
                .limit(self.batch_size)
            )
            rows = (await session.execute(stmt)).all()
            for config, endpoint, project, service in rows:
                if endpoint.method.upper() not in {"GET", "HEAD"} and not config.safety_acknowledged:
                    # Defense in depth: never execute an unacknowledged write request.
                    config.is_paused = True
                    config.next_run_at = None
                    continue
                interval = max(1, int(config.interval_s or 60))
                jitter = self.rng.uniform(0.0, min(interval * 0.1, 30.0))
                config.last_run_at = now
                config.next_run_at = now + timedelta(seconds=interval + jitter)
                config.updated_at = now
                jobs.append((endpoint.id, self._host_key(config, endpoint, project, service)))
            await session.commit()
        if not jobs:
            return []

        global_semaphore = asyncio.Semaphore(self.global_limit)
        runner = self.check_runner or self._default_runner
        host_semaphores: dict[str, asyncio.Semaphore] = {}

        async def run_job(endpoint_id: UUID, host: str) -> Any:
            async with global_semaphore:
                semaphore = host_semaphores.get(host)
                if semaphore is None:
                    semaphore = asyncio.Semaphore(self.per_host_limit)
                    host_semaphores[host] = semaphore
                async with semaphore:
                    try:
                        return await runner(endpoint_id)
                    except Exception:
                        logger.exception("Scheduled check failed for endpoint %s", endpoint_id)
                        return None

        return list(await asyncio.gather(*(run_job(endpoint_id, host) for endpoint_id, host in jobs)))

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        logger.info("Scheduler loop started")
        while not stop_event.is_set():
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Scheduler tick failed")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.poll_interval)
            except TimeoutError:
                continue
        logger.info("Scheduler loop stopped")
