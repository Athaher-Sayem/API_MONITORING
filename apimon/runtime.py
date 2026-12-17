from __future__ import annotations

import asyncio
import logging
from typing import Any

from apimon.core.events import EventBus
from apimon.core.time import utcnow
from apimon.monitor.results import DEFAULT_RETENTION, prune_retention

logger = logging.getLogger("apimon.runtime")


class Runtime:
    """Owns background workers for the embedded server process."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.settings = app.state.settings
        self.session_factory = app.state.session_factory
        self.secret_box = app.state.secret_box
        self.event_bus = EventBus()
        self.stop_event = asyncio.Event()
        self.tasks: list[asyncio.Task[Any]] = []
        self.scheduler: Any = None

    async def start(self) -> None:
        if self.settings.demo_mode:
            from apimon.demo import demo_simulator_loop

            self.tasks.append(
                asyncio.create_task(
                    demo_simulator_loop(self.session_factory, self.settings, self.event_bus, self.stop_event),
                    name="apimon-demo-simulator",
                )
            )
        else:
            from apimon.monitor.scheduler import Scheduler

            self.scheduler = Scheduler(
                self.session_factory,
                self.settings,
                secret_box=self.secret_box,
                event_bus=self.event_bus,
            )
            self.tasks.append(asyncio.create_task(self.scheduler.run_forever(self.stop_event), name="apimon-scheduler"))
            self._start_optional_workers()
        self.tasks.append(asyncio.create_task(self._retention_loop(), name="apimon-retention"))
        logger.info("Runtime started with %d background task(s)", len(self.tasks))

    def _start_optional_workers(self) -> None:
        """Phase 4+ workers register here without coupling the runtime to their modules."""
        try:
            from apimon.alerts.worker import AlertDeliveryWorker
        except ModuleNotFoundError as exc:
            if (exc.name or "").startswith("apimon.alerts"):
                return
            raise
        worker = AlertDeliveryWorker(
            self.session_factory,
            self.settings,
            self.secret_box,
            poll_interval=1.0,
        )
        self.app.state.alert_worker = worker
        self.tasks.append(asyncio.create_task(worker.run_forever(self.stop_event), name="apimon-alert-delivery"))
        try:
            from apimon.alerts.report_worker import ReportDeliveryWorker
        except ModuleNotFoundError:
            return
        report_worker = ReportDeliveryWorker(self.session_factory, self.settings, self.secret_box)
        self.tasks.append(asyncio.create_task(report_worker.run_forever(self.stop_event), name="apimon-report-digest"))

    def start_discovery_worker(self, runner: Any) -> None:
        if self.settings.demo_mode:
            return
        from apimon.discovery.worker import DiscoveryScheduleWorker

        worker = DiscoveryScheduleWorker(
            self.session_factory,
            self.settings,
            self.secret_box,
            runner,
            self.event_bus,
        )
        self.app.state.discovery_scheduler = worker
        self.tasks.append(
            asyncio.create_task(worker.run_forever(self.stop_event), name="apimon-discovery-scheduler")
        )

    async def _retention_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                from apimon.core.licensing import effective_retention_policy
                from apimon.db.repositories import SettingRepository

                async with self.session_factory() as session:
                    policy = await SettingRepository(session).get("retention", DEFAULT_RETENTION)
                    policy = await effective_retention_policy(session, self.settings, policy)
                    await prune_retention(session, policy, now=utcnow())
                    await session.commit()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Retention job failed")
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=6 * 3600)
            except TimeoutError:
                continue

    async def stop(self) -> None:
        self.stop_event.set()
        for task in self.tasks:
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
