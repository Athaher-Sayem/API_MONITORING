import json
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select

from apimon.alerts.defaults import create_default_rules
from apimon.alerts.rules import dispatch_rule_event, enqueue_alert, get_hygiene, set_hygiene
from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox
from apimon.core.time import utcnow
from apimon.db.engine import create_engine_and_session, init_db
from apimon.db.models import (
    AlertChannel,
    AlertDelivery,
    AlertRule,
    Endpoint,
    EndpointConfig,
    Incident,
    IncidentEvent,
    MaintenanceWindow,
    MetricRollup,
    Project,
    Service,
)
from apimon.incidents.engine import process_check_outcome
from apimon.monitor.results import store_check_result
from apimon.monitor.runner import CheckOutcome


def outcome(*, success: bool, latency: float = 80.0, status: int | None = 200, error_type: str | None = None, category: str = "ok", latency_exceeded: bool = False) -> CheckOutcome:
    if not success:
        status = status if status != 200 else 500
        error_type = error_type or "unexpected_status"
    return CheckOutcome(
        total_ms=latency,
        dns_ms=1.0,
        connect_ms=2.0,
        tls_ms=None,
        ttfb_ms=latency - 3,
        transfer_ms=1.0,
        status_code=status,
        response_size=20,
        error_type=error_type,
        error_message="check failed" if not success else None,
        assertion_failures=[],
        response_headers={},
        body_snippet=None,
        success=success,
        latency_exceeded=latency_exceeded,
    )


async def seed(tmp_path: Path, endpoint_count: int = 1, *, with_channel: bool = True):
    settings = Settings(
        data_dir=tmp_path, secret_key=None, base_url="http://localhost:8000", enable_background=False
    )
    box = SecretBox.from_settings(settings)
    engine, sf = create_engine_and_session(settings)
    await init_db(engine)
    async with sf() as session:
        project = Project(name="Orders", repo_url="https://github.com/acme/orders", webhook_secret_encrypted=box.encrypt("x"))
        session.add(project)
        await session.flush()
        service = Service(project_id=project.id, name="Orders")
        session.add(service)
        await session.flush()
        endpoints = []
        for index in range(endpoint_count):
            endpoint = Endpoint(
                project_id=project.id,
                service_id=service.id,
                method="GET",
                path=f"/api/orders/{index}",
                confidence="high",
                health_state="unknown",
            )
            session.add(endpoint)
            await session.flush()
            config = EndpointConfig(endpoint_id=endpoint.id, is_paused=False, max_latency_ms=100 if index == 0 else None)
            session.add(config)
            endpoints.append((endpoint, config))
        channel = None
        if with_channel:
            channel = AlertChannel(
                project_id=project.id,
                name="Ops webhook",
                channel_type="webhook",
                config_encrypted=box.encrypt(json.dumps({"url": "http://127.0.0.1:9/hook"})),
                is_enabled=True,
            )
            session.add(channel)
        await create_default_rules(session, project)
        await session.flush()
        if with_channel and channel is not None:
            # Default rules deliver to all enabled channels when channel_ids is empty.
            pass
        await session.commit()
        return settings, box, engine, sf, project, service, endpoints, channel


@pytest.mark.asyncio
async def test_two_failures_open_critical_incident_and_one_down_alert(tmp_path: Path):
    settings, box, engine, sf, project, service, endpoints, channel = await seed(tmp_path)
    endpoint, config = endpoints[0]
    now = utcnow().replace(microsecond=0)
    async with sf() as session:
        ep = await session.get(Endpoint, endpoint.id)
        cfg = await session.get(EndpointConfig, config.id)
        d1 = await process_check_outcome(session, ep, cfg, outcome(success=False, status=503), now, settings=settings)
        await session.flush()
        assert ep.health_state == "degraded"
        assert d1 == []
        assert int((await session.execute(select(func.count()).select_from(Incident))).scalar_one()) == 0

        d2 = await process_check_outcome(session, ep, cfg, outcome(success=False, status=503), now + timedelta(seconds=10), settings=settings)
        await session.commit()
        assert ep.health_state == "down"
        incidents = list((await session.execute(select(Incident))).scalars().all())
        assert len(incidents) == 1
        incident = incidents[0]
        assert incident.status == "ongoing" and incident.severity == "critical"
        events = list((await session.execute(select(IncidentEvent).where(IncidentEvent.incident_id == incident.id))).scalars().all())
        assert any(e.event_type == "detected" for e in events)
        down = [d for d in d2 if d.event_type == "down"]
        assert len(down) == 1
        assert down[0].status == "pending"
        assert down[0].incident_id == incident.id
        assert down[0].channel_id == channel.id
        assert down[0].payload["event"] == "down"
        assert down[0].payload["status_code"] == 503

        d3 = await process_check_outcome(session, ep, cfg, outcome(success=False, status=503), now + timedelta(seconds=20), settings=settings)
        await session.commit()
        assert [d for d in d3 if d.event_type == "down"] == []
        assert int((await session.execute(select(func.count()).select_from(Incident))).scalar_one()) == 1
        deliveries = list((await session.execute(select(AlertDelivery).where(AlertDelivery.event_type == "down"))).scalars().all())
        assert len(deliveries) == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_recovery_requires_two_successes_and_sends_one_recovery_alert(tmp_path: Path):
    settings, box, engine, sf, project, service, endpoints, channel = await seed(tmp_path)
    endpoint, config = endpoints[0]
    now = utcnow().replace(microsecond=0)
    async with sf() as session:
        ep = await session.get(Endpoint, endpoint.id)
        cfg = await session.get(EndpointConfig, config.id)
        await process_check_outcome(session, ep, cfg, outcome(success=False), now, settings=settings)
        await process_check_outcome(session, ep, cfg, outcome(success=False), now + timedelta(seconds=10), settings=settings)
        await session.commit()
        assert ep.health_state == "down"

        first = await process_check_outcome(session, ep, cfg, outcome(success=True), now + timedelta(seconds=20), settings=settings)
        await session.flush()
        assert ep.health_state == "down"
        assert [d for d in first if d.event_type == "recovered"] == []
        incident = (await session.execute(select(Incident))).scalar_one()
        assert incident.status == "ongoing"

        second = await process_check_outcome(session, ep, cfg, outcome(success=True), now + timedelta(seconds=30), settings=settings)
        await session.commit()
        assert ep.health_state == "healthy"
        assert incident.status == "resolved" and incident.ended_at is not None and incident.resolved_at is not None
        recovered = [d for d in second if d.event_type == "recovered"]
        assert len(recovered) == 1
        assert recovered[0].severity == "info"
        assert recovered[0].payload["event"] == "recovered"
        events = list((await session.execute(select(IncidentEvent).where(IncidentEvent.incident_id == incident.id))).scalars().all())
        assert any(e.event_type == "recovered" for e in events)
        assert any(e.event_type == "resolved" for e in events)

        third = await process_check_outcome(session, ep, cfg, outcome(success=True), now + timedelta(seconds=40), settings=settings)
        await session.commit()
        assert [d for d in third if d.event_type == "recovered"] == []
    await engine.dispose()


@pytest.mark.asyncio
async def test_latency_breach_creates_degraded_warning_and_latency_alert(tmp_path: Path):
    settings, box, engine, sf, project, service, endpoints, channel = await seed(tmp_path)
    endpoint, config = endpoints[0]
    now = utcnow().replace(microsecond=0)
    async with sf() as session:
        session.add(
            AlertRule(
                project_id=project.id,
                name="Latency over 100ms",
                rule_type="latency",
                severity="warning",
                scope_type="project",
                params={"threshold_ms": 100, "cooldown_minutes": 15},
                channel_ids=[],
                is_enabled=True,
            )
        )
        await session.commit()
        ep = await session.get(Endpoint, endpoint.id)
        cfg = await session.get(EndpointConfig, config.id)
        deliveries = await process_check_outcome(
            session, ep, cfg, outcome(success=True, latency=250, latency_exceeded=True), now, settings=settings
        )
        await session.commit()
        assert ep.health_state == "degraded"
        incident = (await session.execute(select(Incident))).scalar_one()
        assert incident.severity == "warning" and incident.status == "ongoing"
        latency_deliveries = [d for d in deliveries if d.event_type == "latency"]
        assert len(latency_deliveries) == 1
        assert latency_deliveries[0].severity == "warning"
        assert latency_deliveries[0].payload["latency_ms"] == 250

        # One normal success is not enough to recover from degraded.
        one = await process_check_outcome(session, ep, cfg, outcome(success=True, latency=50), now + timedelta(seconds=10), settings=settings)
        await session.flush()
        assert ep.health_state == "degraded"
        assert [d for d in one if d.event_type == "recovered"] == []

        two = await process_check_outcome(session, ep, cfg, outcome(success=True, latency=50), now + timedelta(seconds=20), settings=settings)
        await session.commit()
        assert ep.health_state == "healthy"
        assert incident.status == "resolved"
        assert len([d for d in two if d.event_type == "recovered"]) == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_three_service_failures_create_group_parent_and_suppress_storm(tmp_path: Path):
    settings, box, engine, sf, project, service, endpoints, channel = await seed(tmp_path, endpoint_count=4)
    now = utcnow().replace(microsecond=0)
    async with sf() as session:
        down_before_parent = 0
        for index, (endpoint, config) in enumerate(endpoints[:3]):
            ep = await session.get(Endpoint, endpoint.id)
            cfg = await session.get(EndpointConfig, config.id)
            await process_check_outcome(session, ep, cfg, outcome(success=False), now + timedelta(seconds=index * 5), settings=settings)
            d2 = await process_check_outcome(
                session, ep, cfg, outcome(success=False), now + timedelta(seconds=index * 5 + 2), settings=settings
            )
            down_before_parent += len([d for d in d2 if d.event_type == "down"])
        await session.commit()
        incidents = list((await session.execute(select(Incident))).scalars().all())
        parents = [i for i in incidents if i.is_group]
        children = [i for i in incidents if not i.is_group]
        assert len(parents) == 1
        assert len(children) == 3
        parent = parents[0]
        assert parent.title.startswith("Service outage: Orders")
        assert parent.status == "ongoing" and parent.severity == "critical"
        assert all(child.parent_id == parent.id for child in children)
        parent_events = list((await session.execute(select(IncidentEvent).where(IncidentEvent.incident_id == parent.id))).scalars().all())
        assert any(e.event_type == "grouped" for e in parent_events)

        # Fourth failing endpoint joins the existing parent without a new down alert.
        ep4 = await session.get(Endpoint, endpoints[3][0].id)
        cfg4 = await session.get(EndpointConfig, endpoints[3][1].id)
        await process_check_outcome(session, ep4, cfg4, outcome(success=False), now + timedelta(seconds=40), settings=settings)
        result4 = await process_check_outcome(session, ep4, cfg4, outcome(success=False), now + timedelta(seconds=45), settings=settings)
        await session.commit()
        assert [d for d in result4 if d.event_type == "down"] == []
        children = list((await session.execute(select(Incident).where(Incident.is_group.is_(False)))).scalars().all())
        assert len(children) == 4
        assert all(child.parent_id == parent.id for child in children)
        deliveries = list((await session.execute(select(AlertDelivery).where(AlertDelivery.event_type == "down"))).scalars().all())
        # Two earlier individual down alerts plus one grouped parent alert; joining the parent adds none.
        assert len(deliveries) == down_before_parent == 3
        assert any(d.incident_id == parent.id for d in deliveries)
    await engine.dispose()


@pytest.mark.asyncio
async def test_maintenance_suppresses_state_changes_alerts_and_rollups(tmp_path: Path):
    settings, box, engine, sf, project, service, endpoints, channel = await seed(tmp_path)
    endpoint, config = endpoints[0]
    now = utcnow().replace(microsecond=0)
    async with sf() as session:
        session.add(
            MaintenanceWindow(
                project_id=project.id,
                name="Deploy window",
                starts_at=now - timedelta(hours=1),
                ends_at=now + timedelta(hours=1),
                recurrence="none",
                timezone="UTC",
                scope_type="project",
                suppress_alerts=True,
            )
        )
        await session.commit()
        ep = await session.get(Endpoint, endpoint.id)
        cfg = await session.get(EndpointConfig, config.id)
        for i in range(3):
            deliveries = await process_check_outcome(session, ep, cfg, outcome(success=False), now + timedelta(seconds=i), settings=settings)
            assert deliveries == []
        await session.commit()
        assert ep.health_state == "unknown"
        assert int((await session.execute(select(func.count()).select_from(Incident))).scalar_one()) == 0
        assert int((await session.execute(select(func.count()).select_from(AlertDelivery))).scalar_one()) == 0

        result = await store_check_result(
            session, ep.id, outcome(success=False), checked_at=now, in_maintenance=True, endpoint=None
        )
        await session.commit()
        assert result.in_maintenance is True
        assert int((await session.execute(select(func.count()).select_from(MetricRollup))).scalar_one()) == 0
        assert ep.consecutive_failures == 0
    await engine.dispose()


@pytest.mark.asyncio
async def test_mute_and_quiet_hours_suppress_non_critical_alerts(tmp_path: Path):
    settings, box, engine, sf, project, service, endpoints, channel = await seed(tmp_path)
    endpoint, config = endpoints[0]
    now = utcnow().replace(microsecond=0)
    async with sf() as session:
        ep = await session.get(Endpoint, endpoint.id)
        cfg = await session.get(EndpointConfig, config.id)
        await process_check_outcome(session, ep, cfg, outcome(success=False), now, settings=settings)
        await process_check_outcome(session, ep, cfg, outcome(success=False), now + timedelta(seconds=10), settings=settings)
        incident = (await session.execute(select(Incident))).scalar_one()
        await session.flush()
        # Mute the incident: new down dispatches for it are suppressed.
        incident.muted_until = now + timedelta(hours=1)
        down_rule = (await session.execute(select(AlertRule).where(AlertRule.rule_type == "down"))).scalar_one()
        from apimon.alerts.rules import resolve_channels

        channels = await resolve_channels(session, project.id, down_rule)
        hygiene = await get_hygiene(session, project.id)
        muted = await enqueue_alert(
            session,
            project_id=project.id,
            rule=down_rule,
            channel=channels[0],
            endpoint=ep,
            event_type="down",
            payload={"summary": "muted"},
            hygiene=hygiene,
            incident_id=incident.id,
            dedupe_key="mute-test",
            now=now + timedelta(seconds=20),
        )
        assert muted is not None  # direct enqueue does not apply incident mute; dispatch does
        deliveries_before = int((await session.execute(select(func.count()).select_from(AlertDelivery))).scalar_one())
        dispatched = await dispatch_rule_event(
            session,
            project=project,
            endpoint=ep,
            event_type="down",
            payload_base={"summary": "should be muted"},
            settings=settings,
            now=now + timedelta(seconds=30),
            incident_id=incident.id,
            dedupe_key="muted-dispatch",
        )
        assert dispatched == []
        assert int((await session.execute(select(func.count()).select_from(AlertDelivery))).scalar_one()) == deliveries_before

        # Quiet hours: warning latency alerts are suppressed, critical alerts still go out.
        hygiene = await set_hygiene(
            session,
            project.id,
            {
                "quiet_hours_enabled": True,
                "quiet_hours_start": "00:00",
                "quiet_hours_end": "23:59",
                "timezone": "UTC",
            },
        )
        warning_rule = AlertRule(
            project_id=project.id,
            name="Warning latency",
            rule_type="latency",
            severity="warning",
            scope_type="project",
            params={"threshold_ms": 50},
            channel_ids=[],
            is_enabled=True,
        )
        session.add(warning_rule)
        await session.flush()
        warning = await dispatch_rule_event(
            session,
            project=project,
            endpoint=ep,
            event_type="latency",
            payload_base={"summary": "slow"},
            settings=settings,
            now=now + timedelta(minutes=1),
            metric={"latency_ms": 200, "latency_exceeded": True},
            rule_type="latency",
        )
        assert warning == []
        critical = await dispatch_rule_event(
            session,
            project=project,
            endpoint=ep,
            event_type="down",
            payload_base={"summary": "critical outage"},
            settings=settings,
            now=now + timedelta(minutes=1),
            dedupe_key="critical-quiet-test",
            rule_type="down",
        )
        await session.commit()
        assert len(critical) == 1
        assert hygiene["quiet_hours_enabled"] is True
    await engine.dispose()
