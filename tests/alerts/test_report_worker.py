import socket
import time
from datetime import timedelta
from pathlib import Path

import pytest
from aiosmtpd.controller import Controller
from sqlalchemy import select

from apimon.alerts.report_worker import ReportDeliveryWorker, render_report_digest
from apimon.alerts.rules import encrypt_channel_config
from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox
from apimon.core.time import utcnow
from apimon.db.engine import create_engine_and_session, init_db
from apimon.db.models import AlertChannel, Endpoint, Project, ReportSchedule, Service


class SMTPCollector:
    def __init__(self) -> None:
        self.messages: list = []

    async def handle_DATA(self, server, session, envelope):  # noqa: N802
        self.messages.append(envelope)
        return "250 Message accepted for delivery"


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def test_render_report_digest_contains_summary_and_sla_rows():
    report = {
        "project": {"id": "p1", "name": "Orders API"},
        "range": {"start": "2026-12-01T00:00:00Z", "end": "2026-12-08T00:00:00Z", "resolution": "1h"},
        "sla_target": 99.9,
        "summary": {"uptime_percent": 99.95, "avg_ms": 80.5, "p95_ms": 150.2, "error_rate": 0.05, "count": 12000},
        "rows": [
            {"method": "GET", "path": "/api/orders", "count": 1000, "uptime_percent": 99.5, "avg_ms": 90.0, "p95_ms": 160.0, "sla_met": False, "no_data": False},
            {"method": "GET", "path": "/api/health", "count": 500, "uptime_percent": 100.0, "avg_ms": 10.0, "p95_ms": 20.0, "sla_met": True, "no_data": False},
        ],
    }
    subject, text_body, html_body = render_report_digest(report, "weekly")
    assert subject == "[APIMon] Weekly report: Orders API"
    assert "Overall uptime: 99.95%" in text_body
    assert "GET /api/orders" in text_body and "BREACH" in text_body
    assert "GET /api/health" in text_body
    assert "SLA target 99.9%" in html_body
    assert "Orders API" in html_body


@pytest.mark.asyncio
async def test_due_report_is_emailed_once_via_smtp(tmp_path: Path):
    settings = Settings(data_dir=tmp_path / "data", secret_key=None, base_url="http://localhost:8000", enable_background=False)
    box = SecretBox.from_settings(settings)
    engine, sf = create_engine_and_session(settings)
    await init_db(engine)
    now = utcnow().replace(microsecond=0)
    smtp = SMTPCollector()
    port = _free_port()
    controller = Controller(smtp, hostname="127.0.0.1", port=port)
    controller.start()
    try:
        async with sf() as session:
            project = Project(name="Digest API", webhook_secret_encrypted=box.encrypt("x"))
            session.add(project)
            await session.flush()
            service = Service(project_id=project.id, name="Digest API")
            session.add(service)
            await session.flush()
            session.add(Endpoint(project_id=project.id, service_id=service.id, method="GET", path="/api/health", confidence="high"))
            config_encrypted = await encrypt_channel_config(
                box,
                "email",
                {
                    "host": "127.0.0.1",
                    "port": port,
                    "tls_mode": "none",
                    "from_address": "reports@apimon.local",
                    "to_addresses": ["fallback@example.com"],
                },
            )
            session.add(AlertChannel(project_id=project.id, name="Email", channel_type="email", config_encrypted=config_encrypted, is_enabled=True))
            session.add(
                ReportSchedule(
                    project_id=project.id,
                    name="Weekly report",
                    frequency="weekly",
                    recipients=["cto@example.com"],
                    is_enabled=True,
                    created_at=now - timedelta(days=8),
                )
            )
            await session.commit()

        worker = ReportDeliveryWorker(sf, settings, box)
        assert await worker.process_due(now=now) == 1
        deadline = time.time() + 3
        while not smtp.messages and time.time() < deadline:
            import asyncio

            await asyncio.sleep(0.05)
        assert len(smtp.messages) == 1
        envelope = smtp.messages[0]
        assert envelope.rcpt_tos == ["cto@example.com"]
        raw = envelope.content.decode("utf-8", errors="ignore")
        assert "Subject: [APIMon] Weekly report: Digest API" in raw
        assert "Overall uptime" in raw

        # Not due again until the next weekly period.
        assert await worker.process_due(now=now + timedelta(days=1)) == 0
        async with sf() as session:
            schedule = (await session.execute(select(ReportSchedule))).scalar_one()
            assert schedule.last_sent_at is not None
        assert await worker.process_due(now=now + timedelta(days=8)) == 1
    finally:
        controller.stop()
        await engine.dispose()
