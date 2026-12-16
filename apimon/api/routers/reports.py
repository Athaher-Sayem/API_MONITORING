from __future__ import annotations

import csv
import io
import re
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.auth import add_audit
from apimon.core.branding import PRODUCT_NAME
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.core.time import isoformat, utcnow
from apimon.db.enums import Role
from apimon.db.models import Endpoint, Project, ReportSchedule, Service
from apimon.db.repositories import SettingRepository
from apimon.monitor.queries import (
    aggregate_rollups,
    choose_resolution,
    fetch_rollups,
    parse_range,
    summarize_rollups,
)
from apimon.scanner.service import get_project_or_404

router = APIRouter(prefix="/api/v1", tags=["reports"])

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ReportScheduleRequest(BaseModel):
    frequency: Literal["daily", "weekly", "monthly"] = "weekly"
    recipients: list[str] = Field(default_factory=list, max_length=20)
    is_enabled: bool = True


async def _build_report(
    db: AsyncSession, project: Project, settings: Any, range_key: str = "30d", start: str | None = None, end: str | None = None
) -> dict[str, Any]:
    start_dt, end_dt = parse_range(range_key, start, end)
    resolution = choose_resolution(start_dt, end_dt, "auto")
    rows = await fetch_rollups(db, project_id=project.id, start=start_dt, end=end_dt, resolution=resolution)
    summary = summarize_rollups(rows)
    sla_target = float(await SettingRepository(db).get("sla_target", 99.9) or 99.9)
    endpoint_rows = (
        await db.execute(
            select(Endpoint, Service.name)
            .join(Service, Service.id == Endpoint.service_id, isouter=True)
            .where(Endpoint.project_id == project.id, Endpoint.deleted_at.is_(None))
            .order_by(Endpoint.path.asc(), Endpoint.method.asc())
        )
    ).all()
    by_endpoint: dict[UUID, list] = {}
    for row in rows:
        by_endpoint.setdefault(row.endpoint_id, []).append(row)
    items: list[dict[str, Any]] = []
    for endpoint, service_name in endpoint_rows:
        stats = summarize_rollups(by_endpoint.get(endpoint.id, []))
        no_data = stats["count"] == 0
        items.append(
            {
                "endpoint_id": str(endpoint.id),
                "method": endpoint.method,
                "path": endpoint.path,
                "name": endpoint.name,
                "service_name": service_name,
                "count": stats["count"],
                "uptime_percent": stats["uptime_percent"] if not no_data else None,
                "avg_ms": stats["avg_ms"],
                "p95_ms": stats["p95_ms"],
                "p99_ms": stats["p99_ms"],
                "error_rate": stats["error_rate"],
                "apdex": stats["apdex"],
                "no_data": no_data,
                "sla_met": (stats["uptime_percent"] >= sla_target) if not no_data else None,
            }
        )
    services: dict[str, list] = {}
    for row in rows:
        services.setdefault("all", []).append(row)
    return {
        "generated_at": isoformat(utcnow()),
        "product_name": PRODUCT_NAME,
        "project": {"id": str(project.id), "name": project.name},
        "range": {"range": range_key, "start": isoformat(start_dt), "end": isoformat(end_dt), "resolution": resolution},
        "sla_target": sla_target,
        "summary": summary,
        "series": aggregate_rollups(rows),
        "rows": items,
    }


@router.get("/projects/{project_id}/reports/summary")
async def report_summary(
    project_id: UUID,
    request: Request,
    range_key: str = Query(default="30d", alias="range"),
    start: str | None = None,
    end: str | None = None,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await get_project_or_404(db, project_id)
    return await _build_report(db, project, request.app.state.settings, range_key, start, end)


@router.get("/projects/{project_id}/reports/export.csv")
async def report_csv(
    project_id: UUID,
    request: Request,
    range_key: str = Query(default="30d", alias="range"),
    start: str | None = None,
    end: str | None = None,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    project = await get_project_or_404(db, project_id)
    report = await _build_report(db, project, request.app.state.settings, range_key, start, end)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["endpoint_id", "method", "path", "service", "requests", "uptime_percent", "avg_ms", "p95_ms", "p99_ms", "error_rate", "apdex", "sla_target", "sla_met"]
    )
    for row in report["rows"]:
        writer.writerow(
            [
                row["endpoint_id"],
                row["method"],
                row["path"],
                row["service_name"] or "",
                row["count"],
                "" if row["uptime_percent"] is None else row["uptime_percent"],
                row["avg_ms"],
                row["p95_ms"],
                row["p99_ms"],
                row["error_rate"],
                row["apdex"],
                report["sla_target"],
                "" if row["sla_met"] is None else ("yes" if row["sla_met"] else "no"),
            ]
        )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="apimon-report-{project.id}.csv"'},
    )


def _safe(text: Any) -> str:
    return str(text if text is not None else "").encode("latin-1", "replace").decode("latin-1")


@router.get("/projects/{project_id}/reports/export.pdf")
async def report_pdf(
    project_id: UUID,
    request: Request,
    range_key: str = Query(default="30d", alias="range"),
    start: str | None = None,
    end: str | None = None,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    project = await get_project_or_404(db, project_id)
    report = await _build_report(db, project, request.app.state.settings, range_key, start, end)
    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm)
    styles = getSampleStyleSheet()
    story: list[Any] = [
        Paragraph(f"<b>{_safe(PRODUCT_NAME)} — Uptime &amp; Performance Report</b>", styles["Title"]),
        Paragraph(f"{_safe(report['project']['name'])} · {_safe(report['range']['start'])} to {_safe(report['range']['end'])}", styles["Normal"]),
        Spacer(1, 8),
    ]
    summary = report["summary"]
    summary_rows = [
        ["Overall uptime", f"{summary['uptime_percent']}%", "SLA target", f"{report['sla_target']}%"],
        ["Avg response", f"{summary['avg_ms']} ms", "p95 latency", f"{summary['p95_ms']} ms"],
        ["Total requests", str(summary["count"]), "Error rate", f"{summary['error_rate']}%"],
        ["Apdex", str(summary["apdex"]), "Open SLA breaches", str(sum(1 for r in report["rows"] if r["sla_met"] is False))],
    ]
    summary_table = Table(summary_rows, colWidths=[34 * mm, 42 * mm, 34 * mm, 42 * mm])
    summary_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f6f7f9")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e4e7ec")),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#0f172a")),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story += [summary_table, Spacer(1, 12), Paragraph("<b>Endpoint SLA summary</b>", styles["Heading2"])]
    table_data = [["Endpoint", "Requests", "Uptime", "Avg ms", "p95 ms", "Error %", "SLA"]]
    for row in report["rows"][:100]:
        uptime = "no data" if row["uptime_percent"] is None else f"{row['uptime_percent']}%"
        sla = "—" if row["sla_met"] is None else ("PASS" if row["sla_met"] else "BREACH")
        table_data.append(
            [
                _safe(f"{row['method']} {row['path']}"),
                str(row["count"]),
                uptime,
                str(row["avg_ms"]),
                str(row["p95_ms"]),
                str(row["error_rate"]),
                sla,
            ]
        )
    endpoint_table = Table(table_data, repeatRows=1, colWidths=[62 * mm, 18 * mm, 22 * mm, 18 * mm, 18 * mm, 18 * mm, 20 * mm])
    endpoint_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#6366f1")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#e4e7ec")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("PADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story += [endpoint_table, Spacer(1, 10), Paragraph(f"Generated at {_safe(report['generated_at'])}", styles["Italic"])]
    document.build(story)
    return Response(
        content=buffer.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="apimon-report-{project.id}.pdf"'},
    )


@router.get("/projects/{project_id}/report-schedule")
async def get_report_schedule(
    project_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    schedule = (
        await db.execute(select(ReportSchedule).where(ReportSchedule.project_id == project_id).order_by(ReportSchedule.created_at.asc()))
    ).scalars().first()
    if schedule is None:
        return {"id": None, "project_id": str(project_id), "frequency": "weekly", "recipients": [], "is_enabled": False, "last_sent_at": None}
    return {
        "id": str(schedule.id),
        "project_id": str(schedule.project_id),
        "frequency": schedule.frequency,
        "recipients": schedule.recipients,
        "is_enabled": schedule.is_enabled,
        "last_sent_at": isoformat(schedule.last_sent_at),
    }


@router.put("/projects/{project_id}/report-schedule")
async def upsert_report_schedule(
    project_id: UUID,
    payload: ReportScheduleRequest,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await get_project_or_404(db, project_id)
    recipients = [item.strip() for item in payload.recipients if item.strip()]
    if any(not _EMAIL_RE.match(item) for item in recipients):
        from apimon.core.errors import AppError

        raise AppError("invalid_recipients", "All report recipients must be valid email addresses", status_code=422)
    if payload.is_enabled and not recipients:
        from apimon.core.errors import AppError

        raise AppError("missing_recipients", "Add at least one recipient to enable scheduled reports", status_code=422)
    schedule = (
        await db.execute(select(ReportSchedule).where(ReportSchedule.project_id == project_id).order_by(ReportSchedule.created_at.asc()))
    ).scalars().first()
    if schedule is None:
        schedule = ReportSchedule(project_id=project_id, name=f"{payload.frequency.title()} report")
        db.add(schedule)
    schedule.frequency = payload.frequency
    schedule.recipients = recipients
    schedule.is_enabled = payload.is_enabled
    await db.flush()
    add_audit(db, action="report_schedule.updated", user_id=ctx.user.id, entity_type="project", entity_id=project_id, ip_address=request.client.host if request.client else None)
    await db.commit()
    return {
        "id": str(schedule.id),
        "project_id": str(project_id),
        "frequency": schedule.frequency,
        "recipients": schedule.recipients,
        "is_enabled": schedule.is_enabled,
        "last_sent_at": isoformat(schedule.last_sent_at),
    }
