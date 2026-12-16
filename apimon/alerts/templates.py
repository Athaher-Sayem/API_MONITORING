from __future__ import annotations

import html
from typing import Any

SEVERITY_COLORS = {
    "critical": "#ef4444",
    "warning": "#f59e0b",
    "info": "#38bdf8",
}
EVENT_TITLES = {
    "down": "Endpoint is down",
    "recovered": "Endpoint recovered",
    "latency": "High latency detected",
    "error_rate": "Error rate above threshold",
    "status_5xx_spike": "5xx responses spiking",
    "ssl_expiring": "TLS certificate expiring",
    "sdk_no_data": "No SDK data received",
    "escalation": "Incident still ongoing",
    "test": "Test alert",
}


def _escape(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def render_alert_email(payload: dict[str, Any], *, product_name: str = "APIMon") -> tuple[str, str, str]:
    event = str(payload.get("event") or "alert")
    severity = str(payload.get("severity") or "warning")
    endpoint = payload.get("endpoint") or {}
    project = payload.get("project") or {}
    title = EVENT_TITLES.get(event, event.replace("_", " ").title())
    subject = f"[{product_name}] {title}: {endpoint.get('method', '')} {endpoint.get('path', '')}".strip()
    summary = str(payload.get("summary") or payload.get("message") or title)
    status_code = payload.get("status_code")
    error = payload.get("error_type") or payload.get("error_message")
    latency = payload.get("latency_ms")
    occurred = payload.get("occurred_at") or ""
    dashboard_url = str(payload.get("dashboard_url") or "")

    lines = [
        f"{title} ({severity.upper()})",
        "",
        summary,
        "",
        f"Project:    {project.get('name', '')}",
        f"Endpoint:   {endpoint.get('method', '')} {endpoint.get('path', '')}",
    ]
    if endpoint.get("name"):
        lines.append(f"Name:       {endpoint.get('name')}")
    if status_code is not None:
        lines.append(f"Status:     {status_code}")
    if latency is not None:
        lines.append(f"Latency:    {latency} ms")
    if error:
        lines.append(f"Error:      {error}")
    lines.append(f"Time (UTC): {occurred}")
    if dashboard_url:
        lines.extend(["", f"View in dashboard: {dashboard_url}"])
    text_body = "\n".join(lines)

    color = SEVERITY_COLORS.get(severity.lower(), "#6366f1")
    detail_rows = [
        ("Project", _escape(project.get("name", ""))),
        ("Endpoint", f"<span style=\"font-family:ui-monospace,Menlo,monospace\">{_escape(endpoint.get('method', ''))} {_escape(endpoint.get('path', ''))}</span>"),
    ]
    if endpoint.get("name"):
        detail_rows.append(("Name", _escape(endpoint.get("name"))))
    if status_code is not None:
        detail_rows.append(("Status code", _escape(status_code)))
    if latency is not None:
        detail_rows.append(("Latency", f"{_escape(latency)} ms"))
    if error:
        detail_rows.append(("Error", _escape(error)))
    detail_rows.append(("Time (UTC)", _escape(occurred)))
    rows_html = "".join(
        f"<tr><td style=\"padding:8px 12px 8px 0;color:#64748b;font-size:13px;vertical-align:top;white-space:nowrap\">{label}</td>"
        f"<td style=\"padding:8px 0;color:#0f172a;font-size:13px;vertical-align:top\">{value}</td></tr>"
        for label, value in detail_rows
    )
    button = (
        f"<a href=\"{_escape(dashboard_url)}\" style=\"display:inline-block;background:{color};color:#ffffff;"
        "text-decoration:none;font-weight:600;font-size:14px;padding:11px 18px;border-radius:8px\">View in dashboard</a>"
        if dashboard_url
        else ""
    )
    html_body = f"""<!doctype html>
<html><body style="margin:0;padding:0;background:#f6f7f9;font-family:Inter,-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f6f7f9;padding:28px 12px">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:580px;background:#ffffff;border:1px solid #e4e7ec;border-radius:12px;overflow:hidden">
        <tr><td style="background:{color};padding:20px 24px;color:#ffffff">
          <div style="font-size:12px;letter-spacing:0.12em;text-transform:uppercase;opacity:0.9">{_escape(severity)} · {_escape(product_name)}</div>
          <div style="font-size:21px;font-weight:700;margin-top:6px">{_escape(title)}</div>
        </td></tr>
        <tr><td style="padding:24px">
          <p style="margin:0 0 16px;color:#0f172a;font-size:15px;line-height:1.55">{_escape(summary)}</p>
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0">{rows_html}</table>
          <div style="margin-top:22px">{button}</div>
        </td></tr>
        <tr><td style="padding:14px 24px;background:#f8fafc;border-top:1px solid #e4e7ec;color:#64748b;font-size:12px">
          You are receiving this because an alert rule matched in {_escape(product_name)}.
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>"""
    return subject, text_body, html_body


def render_plain_text(payload: dict[str, Any]) -> str:
    return render_alert_email(payload)[1]
