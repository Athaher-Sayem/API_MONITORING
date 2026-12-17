from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox
from apimon.discovery.service import execute_discovery_run

logger = logging.getLogger("apimon.discovery.runner")


class DiscoveryRunner:
    """Schedules URL discovery jobs on the server event loop and tracks them for shutdown."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        box: SecretBox | None = None,
        event_bus: Any = None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.box = box
        self.event_bus = event_bus
        self.tasks: set[asyncio.Task[Any]] = set()

    def submit(self, run_id: UUID) -> asyncio.Task[Any]:
        task = asyncio.create_task(
            execute_discovery_run(run_id, self.session_factory, self.settings, self.box, self.event_bus),
            name=f"apimon-discovery-{run_id}",
        )
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    @property
    def active_count(self) -> int:
        return len(self.tasks)

    async def shutdown(self) -> None:
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks.clear()
