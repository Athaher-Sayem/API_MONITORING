from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apimon.alerts.channels.email import send_email_message
from apimon.alerts.rules import decrypt_channel_config
from apimon.core.branding import PRODUCT_NAME
from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox
from apimon.core.time import ensure_utc, utcnow
from apimon.db.models import AlertChannel, Project, ReportSchedule

logger = logging.getLogger("apimon.alerts.report_worker")

PERIOD_DAYS = {"daily": 1, "weekly": 7, "monthly": 30}


def render_report_digest(report: dict[str, Any], frequency: str, product_name: str = PRODUCT_NAME) -> tuple[str, str, str]:
    project_name = report["project"]["name"]
    summary = report["summary"]
    subject = f"[{product_name}] {frequency.title()} report: {project_name}"
    rows = sorted(
        [row for row in report["rows"] if not row.get("no_data")],
        key=lambda row: (row.get("uptime_percent") if row.get("uptime_percent") is not None else 100.0, row.get("avg_ms", 0)),
    )
    breaches = [row for row in rows if row.get("sla_met") is False]
    lines = [
        f"{frequency.title()} APIMon report for {project_name}",
        f"Period: {report['range']['start']} to {report['range']['end']}",
        "",
        f"Overall uptime: {summary['uptime_percent']}% (SLA target {report['sla_target']}%)",
        f"Requests: {summary['count']}  |  Avg latency: {summary['avg_ms']} ms  |  p95: {summary['p95_ms']} ms  |  Error rate: {summary['error_rate']}%",
        f"SLA breaches: {len(breaches)}",
        "",
        "Slowest / least available endpoints:",
    ]
    for row in rows[:10]:
        uptime = row["uptime_percent"]
        lines.append(f"- {row['method']} {row['path']}: uptime {uptime}% | avg {row['avg_ms']} ms | p95 {row['p95_ms']} ms | {'BREACH' if row.get('sla_met') is False else 'OK'}")
    dashboard_url = f"{report.get('dashboard_url', '')}/reports"
    if report.get("dashboard_url"):
        lines += ["", f"Open reports: {dashboard_url}"]
    text_body = "\n".join(lines)

    row_html = "".join(
        "<tr>"
        f"<td style=\"padding:6px 8px;border-bottom:1px solid #e4e7ec;font-family:ui-monospace,Menlo,monospace;font-size:12px\">{html.escape(str(row['method']))} {html.escape(str(row['path']))}</td>"
        f"<td style=\"padding:6px 8px;border-bottom:1px solid #e4e7ec;font-size:12px;text-align:right\">{row['count']}</td>"
        f"<td style=\"padding:6px 8px;border-bottom:1px solid #e4e7ec;font-size:12px;text-align:right\">{row['uptime_percent']}%</td>"
        f"<td style=\"padding:6px 8px;border-bottom:1px solid #e4e7ec;font-size:12px;text-align:right\">{row['avg_ms']} ms</td>"
        f"<td style=\"padding:6px 8px;border-bottom:1px solid #e4e7ec;font-size:12px;text-align:right\">{row['p95_ms']} ms</td>"
        f"<td style=\"padding:6px 8px;border-bottom:1px solid #e4e7ec;font-size:12px;text-align:center\">{'BREACH' if row.get('sla_met') is False else 'OK'}</td>"
        "</tr>"
        for row in rows[:25]
    )
    html_body = f"""<!doctype html><html><body style="margin:0;background:#f6f7f9;font-family:Inter,Arial,sans-serif;color:#0f172a">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="padding:24px 12px"><tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:680px;background:#ffffff;border:1px solid #e4e7ec;border-radius:12px;overflow:hidden">
<tr><td style="background:#6366f1;color:#ffffff;padding:18px 22px"><div style="font-size:12px;text-transform:uppercase;letter-spacing:.1em;opacity:.85">{html.escape(product_name)} · {html.escape(frequency)} report</div><div style="font-size:20px;font-weight:700;margin-top:4px">{html.escape(project_name)}</div></td></tr>
<tr><td style="padding:20px 22px">
<p style="margin:0 0 12px;font-size:13px;color:#475569">Period {html.escape(str(report['range']['start']))} → {html.escape(str(report['range']['end']))}</p>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:16px"><tr>
<td style="padding:10px;background:#f8fafc;border:1px solid #e4e7ec;border-radius:8px"><div style="font-size:11px;color:#64748b">Overall uptime</div><div style="font-size:20px;font-weight:700">{summary['uptime_percent']}%</div></td>
<td style="width:8px"></td><td style="padding:10px;background:#f8fafc;border:1px solid #e4e7ec;border-radius:8px"><div style="font-size:11px;color:#64748b">Avg / p95 latency</div><div style="font-size:20px;font-weight:700">{summary['avg_ms']} / {summary['p95_ms']} ms</div></td>
<td style="width:8px"></td><td style="padding:10px;background:#f8fafc;border:1px solid #e4e7ec;border-radius:8px"><div style="font-size:11px;color:#64748b">Requests / errors</div><div style="font-size:20px;font-weight:700">{summary['count']} / {summary['error_rate']}%</div></td>
</tr></table>
<p style="margin:0 0 8px;font-size:13px"><strong>SLA target {report['sla_target']}%</strong> · {len(breaches)} endpoint breach(es)</p>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse"><thead><tr>
<th style="text-align:left;padding:6px 8px;font-size:11px;color:#64748b;border-bottom:2px solid #e4e7ec">Endpoint</th><th style="text-align:right;padding:6px 8px;font-size:11px;color:#64748b;border-bottom:2px solid #e4e7ec">Req</th><th style="text-align:right;padding:6px 8px;font-size:11px;color:#64748b;border-bottom:2px solid #e4e7ec">Uptime</th><th style="text-align:right;padding:6px 8px;font-size:11px;color:#64748b;border-bottom:2px solid #e4e7ec">Avg</th><th style="text-align:right;padding:6px 8px;font-size:11px;color:#64748b;border-bottom:2px solid #e4e7ec">p95</th><th style="text-align:center;padding:6px 8px;font-size:11px;color:#64748b;border-bottom:2px solid #e4e7ec">SLA</th>
</tr></thead><tbody>{row_html or '<tr><td colspan="6" style="padding:12px;color:#64748b;font-size:13px">No endpoint data in this period.</td></tr>'}</tbody></table>
<p style="margin:18px 0 0;font-size:12px;color:#64748b">Generated by {html.escape(product_name)}. Full CSV/PDF reports are available in the dashboard.</p>
</td></tr></table></td></tr></table></body></html>"""
    return subject, text_body, html_body


class ReportDeliveryWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        secret_box: SecretBox | None,
        *,
        poll_interval: float = 3600.0,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.secret_box = secret_box
        self.poll_interval = poll_interval

    async def process_due(self, now: datetime | None = None) -> int:
        if self.secret_box is None:
            return 0
        now = ensure_utc(now) or utcnow()
        sent = 0
        from apimon.api.routers.reports import _build_report

        async with self.session_factory() as session:
            schedules = list(
                (await session.execute(select(ReportSchedule).where(ReportSchedule.is_enabled.is_(True)))).scalars().all()
            )
            for schedule in schedules:
                period = timedelta(days=PERIOD_DAYS.get(schedule.frequency, 7))
                last_sent = ensure_utc(schedule.last_sent_at)
                created = ensure_utc(schedule.created_at) or now
                due = (last_sent is not None and last_sent <= now - period) or (last_sent is None and created <= now - period)
                if not due:
                    continue
                channel = (
                    await session.execute(
                        select(AlertChannel)
                        .where(
                            AlertChannel.project_id == schedule.project_id,
                            AlertChannel.channel_type == "email",
                            AlertChannel.is_enabled.is_(True),
                        )
                        .order_by(AlertChannel.created_at.asc())
                        .limit(1)
                    )
                ).scalars().first()
                if channel is None:
                    continue
                project = await session.get(Project, schedule.project_id)
                if project is None or project.deleted_at is not None:
                    continue
                config = decrypt_channel_config(self.secret_box, channel)
                recipients = schedule.recipients or config.get("to_addresses") or []
                if not recipients:
                    continue
                config = {**config, "to_addresses": list(recipients)}
                range_key = "1h" if schedule.frequency == "daily" else "7d"
                try:
                    report = await _build_report(session, project, self.settings, range_key)
                    report["dashboard_url"] = self.settings.base_url.rstrip("/")
                    subject, text_body, html_body = render_report_digest(report, schedule.frequency)
                    result = await send_email_message(config, subject, text_body, html_body)
                except Exception as exc:  # pragma: no cover - defensive
                    logger.exception("Scheduled report %s failed: %s", schedule.id, exc)
                    continue
                if result.success:
                    schedule.last_sent_at = now
                    sent += 1
            await session.commit()
        return sent

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                await self.process_due()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Scheduled report worker pass failed")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.poll_interval)
            except TimeoutError:
                continue
