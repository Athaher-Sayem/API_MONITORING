import json
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from sqlalchemy import select

from apimon.alerts.defaults import create_default_rules
from apimon.alerts.rules import encrypt_channel_config
from apimon.alerts.worker import AlertDeliveryWorker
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
    IncidentEndpoint,
    Project,
    Service,
)
from apimon.incidents.engine import process_check_outcome
from apimon.monitor.runner import CheckOutcome


class WorkerWebhookHandler(BaseHTTPRequestHandler):
    calls: list = []
    flaky_count = 0

    def log_message(self, *args):
        return

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        type(self).calls.append({"path": self.path, "body": json.loads(body or b"{}"), "headers": dict(self.headers.items())})
        if self.path == "/flaky":
            type(self).flaky_count += 1
            status = 500 if type(self).flaky_count == 1 else 200
        elif self.path == "/fail":
            status = 503
        else:
            status = 200
        self.send_response(status)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


@pytest.fixture
def hook_server():
    WorkerWebhookHandler.calls = []
    WorkerWebhookHandler.flaky_count = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), WorkerWebhookHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def failure_outcome() -> CheckOutcome:
    return CheckOutcome(
        total_ms=50.0,
        dns_ms=1.0,
        connect_ms=1.0,
        tls_ms=None,
        ttfb_ms=45.0,
        transfer_ms=1.0,
        status_code=500,
        response_size=10,
        error_type="unexpected_status",
        error_message="HTTP 500",
        assertion_failures=[],
        response_headers={},
        body_snippet="error",
        success=False,
    )


async def _seed(tmp_path: Path, settings: Settings, box: SecretBox, sf, channel_config: dict):
    project = Project(name="Worker API", webhook_secret_encrypted=box.encrypt("x"))
    async with sf() as session:
        session.add(project)
        await session.flush()
        service = Service(project_id=project.id, name="Worker API")
        session.add(service)
        await session.flush()
        endpoint = Endpoint(project_id=project.id, service_id=service.id, method="GET", path="/api/orders", confidence="high", health_state="unknown")
        session.add(endpoint)
        await session.flush()
        config = EndpointConfig(endpoint_id=endpoint.id, is_paused=False)
        session.add(config)
        encrypted = await encrypt_channel_config(box, "webhook", channel_config)
        channel = AlertChannel(project_id=project.id, name="Hook", channel_type="webhook", config_encrypted=encrypted, is_enabled=True)
        session.add(channel)
        await create_default_rules(session, project)
        await session.commit()
        return project.id, service.id, endpoint.id, config.id, channel.id


@pytest.mark.asyncio
async def test_worker_retries_webhook_with_exponential_backoff_then_succeeds(tmp_path: Path, hook_server: str):
    settings = Settings(data_dir=tmp_path, secret_key=None, ssrf_allowlist=["127.0.0.0/8"], enable_background=False, base_url="http://localhost:8000")
    box = SecretBox.from_settings(settings)
    engine, sf = create_engine_and_session(settings)
    await init_db(engine)
    project_id, _, endpoint_id, config_id, channel_id = await _seed(
        tmp_path,
        settings,
        box,
        sf,
        {"url": hook_server + "/flaky", "max_attempts": 3, "backoff_seconds": 10, "timeout_s": 2},
    )
    now = utcnow().replace(microsecond=0)
    async with sf() as session:
        endpoint = await session.get(Endpoint, endpoint_id)
        config = await session.get(EndpointConfig, config_id)
        await process_check_outcome(session, endpoint, config, failure_outcome(), now, settings=settings)
        await process_check_outcome(session, endpoint, config, failure_outcome(), now + timedelta(seconds=1), settings=settings)
        await session.commit()

    worker = AlertDeliveryWorker(sf, settings, box, batch_size=10)
    first = await worker.process_pending(now=now + timedelta(seconds=5))
    assert first == {"sent": 0, "retrying": 1, "failed": 0}
    assert WorkerWebhookHandler.flaky_count == 1
    async with sf() as session:
        delivery = (await session.execute(select(AlertDelivery).where(AlertDelivery.event_type == "down"))).scalar_one()
        assert delivery.status == "retrying"
        assert delivery.attempts == 1
        assert delivery.response_status == 500
        assert delivery.last_error and "500" in delivery.last_error
        next_attempt = delivery.next_attempt_at
        assert next_attempt is not None
        from apimon.core.time import ensure_utc

        assert ensure_utc(next_attempt) == now + timedelta(seconds=15)

    not_due = await worker.process_pending(now=now + timedelta(seconds=14))
    assert not_due == {"sent": 0, "retrying": 0, "failed": 0}
    assert WorkerWebhookHandler.flaky_count == 1

    second = await worker.process_pending(now=now + timedelta(seconds=16))
    assert second == {"sent": 1, "retrying": 0, "failed": 0}
    assert WorkerWebhookHandler.flaky_count == 2
    async with sf() as session:
        delivery = (await session.execute(select(AlertDelivery).where(AlertDelivery.event_type == "down"))).scalar_one()
        assert delivery.status == "sent"
        assert delivery.attempts == 2
        assert delivery.response_status == 200
        assert delivery.sent_at is not None
    await engine.dispose()


@pytest.mark.asyncio
async def test_worker_marks_delivery_failed_after_max_attempts(tmp_path: Path, hook_server: str):
    settings = Settings(data_dir=tmp_path, secret_key=None, ssrf_allowlist=["127.0.0.0/8"], enable_background=False)
    box = SecretBox.from_settings(settings)
    engine, sf = create_engine_and_session(settings)
    await init_db(engine)
    _, _, endpoint_id, config_id, _ = await _seed(
        tmp_path, settings, box, sf, {"url": hook_server + "/fail", "max_attempts": 1, "backoff_seconds": 1, "timeout_s": 2}
    )
    now = utcnow().replace(microsecond=0)
    async with sf() as session:
        endpoint = await session.get(Endpoint, endpoint_id)
        config = await session.get(EndpointConfig, config_id)
        await process_check_outcome(session, endpoint, config, failure_outcome(), now, settings=settings)
        await process_check_outcome(session, endpoint, config, failure_outcome(), now + timedelta(seconds=1), settings=settings)
        await session.commit()
    worker = AlertDeliveryWorker(sf, settings, box)
    counts = await worker.process_pending(now=now + timedelta(seconds=5))
    assert counts == {"sent": 0, "retrying": 0, "failed": 1}
    async with sf() as session:
        delivery = (await session.execute(select(AlertDelivery).where(AlertDelivery.event_type == "down"))).scalar_one()
        assert delivery.status == "failed"
        assert delivery.next_attempt_at is None
        assert delivery.response_status == 503
    await engine.dispose()


@pytest.mark.asyncio
async def test_worker_sends_single_escalation_for_ongoing_critical_incident(tmp_path: Path, hook_server: str):
    settings = Settings(data_dir=tmp_path, secret_key=None, ssrf_allowlist=["127.0.0.0/8"], enable_background=False, base_url="http://localhost:8000")
    box = SecretBox.from_settings(settings)
    engine, sf = create_engine_and_session(settings)
    await init_db(engine)
    project_id, service_id, endpoint_id, _, channel_id = await _seed(
        tmp_path, settings, box, sf, {"url": hook_server + "/hook", "max_attempts": 2, "backoff_seconds": 1, "timeout_s": 2}
    )
    now = utcnow().replace(microsecond=0)
    async with sf() as session:
        rule = (await session.execute(select(AlertRule).where(AlertRule.project_id == project_id, AlertRule.rule_type == "down"))).scalar_one()
        rule.params = {**(rule.params or {}), "escalate_after_minutes": 5}
        incident = Incident(
            project_id=project_id,
            service_id=service_id,
            title="GET /api/orders is down",
            status="ongoing",
            severity="critical",
            started_at=now - timedelta(minutes=10),
        )
        session.add(incident)
        await session.flush()
        session.add(IncidentEndpoint(incident_id=incident.id, endpoint_id=endpoint_id, first_failure_at=now - timedelta(minutes=10), error_types=["unexpected_status"]))
        await session.commit()

    worker = AlertDeliveryWorker(sf, settings, box)
    counts = await worker.process_pending(now=now)
    assert counts["sent"] == 1
    assert len(WorkerWebhookHandler.calls) == 1
    call = WorkerWebhookHandler.calls[0]
    assert call["body"]["event"] == "escalation"
    assert "still ongoing" in call["body"]["summary"]
    assert call["body"]["escalation"] is True
    async with sf() as session:
        deliveries = list((await session.execute(select(AlertDelivery).where(AlertDelivery.event_type == "escalation"))).scalars().all())
        assert len(deliveries) == 1
        assert deliveries[0].status == "sent"

    again = await worker.process_pending(now=now + timedelta(minutes=2))
    assert again["sent"] == 0
    assert len(WorkerWebhookHandler.calls) == 1
    await engine.dispose()
