from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apimon.alerts.channels.registry import get_channel
from apimon.alerts.rules import (
    decrypt_channel_config,
    enqueue_alert,
    get_hygiene,
    matching_rules,
    resolve_channels,
)
from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox
from apimon.core.time import ensure_utc, isoformat, utcnow
from apimon.db.models import (
    AlertChannel,
    AlertDelivery,
    AlertRule,
    Endpoint,
    Incident,
    IncidentEndpoint,
    Project,
)
from apimon.incidents.maintenance import endpoint_maintenance_state

logger = logging.getLogger("apimon.alerts.worker")

MAX_BACKOFF_SECONDS = 3600.0


class AlertDeliveryWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        secret_box: SecretBox | None,
        *,
        poll_interval: float = 1.0,
        batch_size: int = 20,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.secret_box = secret_box
        self.poll_interval = poll_interval
        self.batch_size = batch_size

    async def process_pending(self, now: datetime | None = None) -> dict[str, int]:
        now = ensure_utc(now) or utcnow()
        counts = {"sent": 0, "retrying": 0, "failed": 0}
        async with self.session_factory() as session:
            await self._enqueue_escalations(session, now)
            await self._enqueue_sdk_no_data(session, now)
            rows = list(
                (
                    await session.execute(
                        select(AlertDelivery)
                        .where(
                            AlertDelivery.status.in_(["pending", "retrying"]),
                            AlertDelivery.next_attempt_at.is_not(None),
                            AlertDelivery.next_attempt_at <= now,
                        )
                        .order_by(AlertDelivery.next_attempt_at.asc())
                        .limit(self.batch_size)
                    )
                ).scalars().all()
            )
            for delivery in rows:
                outcome = await self._deliver(session, delivery, now)
                counts[outcome] = counts.get(outcome, 0) + 1
            await session.commit()
        return counts

    async def _deliver(self, session: AsyncSession, delivery: AlertDelivery, now: datetime) -> str:
        channel = await session.get(AlertChannel, delivery.channel_id)
        if channel is None or not channel.is_enabled:
            delivery.status = "failed"
            delivery.last_error = "Alert channel is missing or disabled"
            delivery.next_attempt_at = None
            return "failed"
        if self.secret_box is None:
            delivery.status = "failed"
            delivery.last_error = "Secret encryption key is unavailable"
            delivery.next_attempt_at = None
            return "failed"
        config = decrypt_channel_config(self.secret_box, channel)
        try:
            plugin = get_channel(channel.channel_type)
        except ValueError as exc:
            delivery.status = "failed"
            delivery.last_error = str(exc)
            delivery.next_attempt_at = None
            return "failed"
        payload = dict(delivery.payload or {})
        payload["delivery_id"] = str(delivery.id)
        try:
            result = await plugin.send(config, payload, self.settings, self.secret_box)
        except Exception as exc:  # pragma: no cover - defensive
            from apimon.alerts.channels.base import DeliveryResult

            result = DeliveryResult(success=False, error=f"{type(exc).__name__}: {exc}"[:300])
        delivery.attempts = (delivery.attempts or 0) + 1
        delivery.response_status = result.response_status
        if result.success:
            delivery.status = "sent"
            delivery.sent_at = now
            delivery.last_error = None
            delivery.next_attempt_at = None
            return "sent"
        delivery.last_error = (result.error or "Delivery failed")[:500]
        max_attempts = int(config.get("max_attempts", 3) or 3)
        if delivery.attempts >= max_attempts:
            delivery.status = "failed"
            delivery.next_attempt_at = None
            return "failed"
        backoff = float(config.get("backoff_seconds", 30) or 30)
        delay = min(MAX_BACKOFF_SECONDS, backoff * (2 ** (delivery.attempts - 1)))
        delivery.status = "retrying"
        delivery.next_attempt_at = now + timedelta(seconds=delay)
        return "retrying"

    async def _enqueue_escalations(self, session: AsyncSession, now: datetime) -> int:
        incidents = list(
            (
                await session.execute(
                    select(Incident).where(
                        Incident.status != "resolved",
                        Incident.severity == "critical",
                        Incident.muted_until.is_(None) | (Incident.muted_until < now),
                    )
                )
            ).scalars().all()
        )
        child_ids_with_parent = {i.parent_id for i in incidents if i.parent_id is not None}
        created = 0
        for incident in incidents:
            if incident.parent_id is not None:
                continue  # grouped children escalate through their parent
            if not incident.is_group and incident.id in child_ids_with_parent:
                continue
            endpoint = await self._incident_endpoint(session, incident)
            if endpoint is None:
                continue
            project = await session.get(Project, incident.project_id)
            if project is None:
                continue
            _, suppressed = await endpoint_maintenance_state(session, project.id, endpoint, now)
            if suppressed:
                continue
            hygiene = await get_hygiene(session, project.id)
            rules = await matching_rules(session, project.id, "down", endpoint)
            started = ensure_utc(incident.started_at) or now
            for rule in rules:
                params = rule.params or {}
                escalate_minutes = int(
                    params.get("escalate_after_minutes", hygiene.get("escalate_after_minutes", 0)) or 0
                )
                if escalate_minutes <= 0:
                    continue
                if now < started + timedelta(minutes=escalate_minutes):
                    continue
                channels = await resolve_channels(session, project.id, rule)
                for channel in channels:
                    already = (
                        await session.execute(
                            select(AlertDelivery.id).where(
                                AlertDelivery.incident_id == incident.id,
                                AlertDelivery.rule_id == rule.id,
                                AlertDelivery.channel_id == channel.id,
                                AlertDelivery.event_type == "escalation",
                            )
                        )
                    ).first()
                    if already is not None:
                        continue
                    payload = {
                        "event": "escalation",
                        "severity": rule.severity,
                        "rule_id": str(rule.id),
                        "rule_name": rule.name,
                        "incident_id": str(incident.id),
                        "incident_title": incident.title,
                        "summary": f"Incident is still ongoing after {escalate_minutes} minutes: {incident.title}",
                        "project": {"id": str(project.id), "name": project.name},
                        "endpoint": {
                            "id": str(endpoint.id),
                            "name": endpoint.name,
                            "method": endpoint.method,
                            "path": endpoint.path,
                            "service_id": str(endpoint.service_id),
                        },
                        "occurred_at": isoformat(now),
                        "dashboard_url": f"{self.settings.base_url.rstrip('/')}/incidents/{incident.id}",
                        "dedupe_key": f"escalation:{incident.id}:{rule.id}",
                    }
                    delivery = await enqueue_alert(
                        session,
                        project_id=project.id,
                        rule=rule,
                        channel=channel,
                        endpoint=endpoint,
                        event_type="escalation",
                        payload=payload,
                        hygiene=hygiene,
                        incident_id=incident.id,
                        dedupe_key=f"escalation:{incident.id}:{rule.id}",
                        now=now,
                        is_escalation=True,
                    )
                    if delivery is not None:
                        created += 1
        return created

    async def _enqueue_sdk_no_data(self, session: AsyncSession, now: datetime) -> int:
        from apimon.db.models import SdkClient

        rules = list(
            (
                await session.execute(
                    select(AlertRule).where(AlertRule.rule_type == "sdk_no_data", AlertRule.is_enabled.is_(True))
                )
            ).scalars().all()
        )
        created = 0
        for rule in rules:
            project = await session.get(Project, rule.project_id)
            if project is None or project.deleted_at is not None:
                continue
            clients = list(
                (await session.execute(select(SdkClient).where(SdkClient.project_id == project.id))).scalars().all()
            )
            if not clients:
                continue
            minutes = max(1, int((rule.params or {}).get("minutes", 15)))
            endpoint_stmt = select(Endpoint).where(Endpoint.project_id == project.id, Endpoint.deleted_at.is_(None))
            if rule.scope_type == "endpoint" and rule.scope_id is not None:
                endpoint_stmt = endpoint_stmt.where(Endpoint.id == rule.scope_id)
            elif rule.scope_type == "service" and rule.scope_id is not None:
                endpoint_stmt = endpoint_stmt.where(Endpoint.service_id == rule.scope_id)
            elif rule.scope_type == "group" and rule.scope_id is not None:
                endpoint_stmt = endpoint_stmt.where(Endpoint.group_id == rule.scope_id)
            endpoint = (await session.execute(endpoint_stmt.limit(1))).scalars().first()
            if endpoint is None:
                continue
            _, suppressed = await endpoint_maintenance_state(session, project.id, endpoint, now)
            if suppressed:
                continue
            hygiene = await get_hygiene(session, project.id)
            channels = await resolve_channels(session, project.id, rule)
            for client in clients:
                last_seen = ensure_utc(client.last_seen_at)
                if last_seen is None or now - last_seen < timedelta(minutes=minutes):
                    continue
                for channel in channels:
                    payload = {
                        "event": "sdk_no_data",
                        "severity": rule.severity,
                        "rule_id": str(rule.id),
                        "rule_name": rule.name,
                        "summary": f"No SDK data from {client.name} ({client.language}) for over {minutes} minutes. Last seen {isoformat(client.last_seen_at)}.",
                        "project": {"id": str(project.id), "name": project.name},
                        "endpoint": {
                            "id": str(endpoint.id),
                            "name": endpoint.name,
                            "method": endpoint.method,
                            "path": endpoint.path,
                            "service_id": str(endpoint.service_id),
                        },
                        "occurred_at": isoformat(now),
                        "dashboard_url": f"{self.settings.base_url.rstrip('/')}/real-traffic",
                        "dedupe_key": f"sdk_no_data:{rule.id}:{client.id}",
                    }
                    delivery = await enqueue_alert(
                        session,
                        project_id=project.id,
                        rule=rule,
                        channel=channel,
                        endpoint=endpoint,
                        event_type="sdk_no_data",
                        payload=payload,
                        hygiene=hygiene,
                        dedupe_key=f"sdk_no_data:{rule.id}:{client.id}",
                        now=now,
                    )
                    if delivery is not None:
                        created += 1
        return created

    @staticmethod
    async def _incident_endpoint(session: AsyncSession, incident: Incident) -> Endpoint | None:
        if incident.is_group:
            child_ids = list(
                (await session.execute(select(Incident.id).where(Incident.parent_id == incident.id))).scalars().all()
            )
            if not child_ids:
                return None
            link = (
                await session.execute(
                    select(IncidentEndpoint).where(IncidentEndpoint.incident_id.in_(child_ids)).limit(1)
                )
            ).scalar_one_or_none()
        else:
            link = (
                await session.execute(
                    select(IncidentEndpoint).where(IncidentEndpoint.incident_id == incident.id).limit(1)
                )
            ).scalar_one_or_none()
        if link is None:
            return None
        return await session.get(Endpoint, link.endpoint_id)

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        logger.info("Alert delivery worker started")
        while not stop_event.is_set():
            try:
                await self.process_pending()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Alert delivery pass failed")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.poll_interval)
            except TimeoutError:
                continue
        logger.info("Alert delivery worker stopped")
