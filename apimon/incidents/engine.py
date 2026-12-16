from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.alerts.rules import dispatch_rule_event, evaluate_metric_rules, matching_rules
from apimon.core.config import Settings
from apimon.core.time import ensure_utc, utcnow
from apimon.db.models import (
    AlertDelivery,
    Endpoint,
    EndpointConfig,
    Incident,
    IncidentEndpoint,
    IncidentEvent,
    Project,
    Service,
)
from apimon.incidents.maintenance import endpoint_maintenance_state
from apimon.monitor.runner import CheckOutcome


@dataclass
class Thresholds:
    failure: int = 2
    recovery: int = 2
    group_threshold: int = 3
    group_window_seconds: int = 120


async def _thresholds(session: AsyncSession, project_id: UUID, endpoint: Endpoint) -> Thresholds:
    failures, recoveries = 2, 2
    group_threshold, group_window = 3, 120
    for rule in await matching_rules(session, project_id, "down", endpoint):
        params = rule.params or {}
        failures = int(params.get("consecutive_failures", params.get("failure_threshold", failures)) or failures)
        recoveries = int(params.get("consecutive_successes", params.get("recovery_threshold", recoveries)) or recoveries)
        group_threshold = int(params.get("group_threshold", group_threshold) or group_threshold)
        group_window = int(params.get("group_window_seconds", group_window) or group_window)
    return Thresholds(
        failure=max(1, failures),
        recovery=max(1, recoveries),
        group_threshold=max(2, group_threshold),
        group_window_seconds=max(1, group_window),
    )


async def _open_incidents_for_endpoint(session: AsyncSession, endpoint_id: UUID) -> list[Incident]:
    rows = (
        await session.execute(
            select(Incident)
            .join(IncidentEndpoint, IncidentEndpoint.incident_id == Incident.id)
            .where(
                IncidentEndpoint.endpoint_id == endpoint_id,
                IncidentEndpoint.recovered_at.is_(None),
                Incident.status != "resolved",
                Incident.is_group.is_(False),
            )
            .order_by(Incident.started_at.desc())
        )
    ).scalars().all()
    return list(rows)


async def _link(session: AsyncSession, incident_id: UUID, endpoint_id: UUID) -> IncidentEndpoint:
    link = (
        await session.execute(
            select(IncidentEndpoint).where(
                IncidentEndpoint.incident_id == incident_id, IncidentEndpoint.endpoint_id == endpoint_id
            )
        )
    ).scalar_one_or_none()
    if link is None:
        link = IncidentEndpoint(incident_id=incident_id, endpoint_id=endpoint_id)
        session.add(link)
        await session.flush()
    return link


def _add_event(
    session: AsyncSession,
    incident_id: UUID,
    at: datetime,
    event_type: str,
    message: str,
    *,
    data: dict[str, Any] | None = None,
    actor_user_id: UUID | None = None,
) -> None:
    session.add(
        IncidentEvent(
            incident_id=incident_id,
            at=ensure_utc(at) or utcnow(),
            event_type=event_type,
            message=message,
            data=data or {},
            actor_user_id=actor_user_id,
        )
    )


def _failure_summary(endpoint: Endpoint, outcome: CheckOutcome) -> str:
    detail = outcome.error_message or outcome.error_type or "check failed"
    if outcome.status_code is not None:
        return f"{endpoint.method} {endpoint.path} failed with HTTP {outcome.status_code}: {detail}"
    return f"{endpoint.method} {endpoint.path} failed: {detail}"


async def _create_child_incident(
    session: AsyncSession,
    endpoint: Endpoint,
    outcome: CheckOutcome,
    checked_at: datetime,
    *,
    severity: str,
    title: str,
    description: str,
    event_type: str,
    event_message: str,
) -> Incident:
    incident = Incident(
        project_id=endpoint.project_id,
        service_id=endpoint.service_id,
        title=title,
        description=description,
        status="ongoing",
        severity=severity,
        started_at=checked_at,
    )
    session.add(incident)
    await session.flush()
    link = IncidentEndpoint(
        incident_id=incident.id,
        endpoint_id=endpoint.id,
        first_failure_at=checked_at,
        error_types=[outcome.error_type] if outcome.error_type else [],
    )
    session.add(link)
    _add_event(
        session,
        incident.id,
        checked_at,
        event_type,
        event_message,
        data={
            "endpoint_id": str(endpoint.id),
            "status_code": outcome.status_code,
            "error_type": outcome.error_type,
            "latency_ms": outcome.total_ms,
        },
    )
    await session.flush()
    return incident


async def _attach_to_group(
    session: AsyncSession,
    child: Incident,
    endpoint: Endpoint,
    checked_at: datetime,
    thresholds: Thresholds,
) -> tuple[Incident | None, str]:
    """Return (parent_incident, mode) where mode is joined / group_created / none."""
    parent = (
        await session.execute(
            select(Incident)
            .where(
                Incident.project_id == endpoint.project_id,
                Incident.service_id == endpoint.service_id,
                Incident.is_group.is_(True),
                Incident.status != "resolved",
            )
            .order_by(Incident.started_at.desc())
        )
    ).scalars().first()
    if parent is not None:
        child.parent_id = parent.id
        _add_event(
            session,
            parent.id,
            checked_at,
            "group_updated",
            f"{endpoint.method} {endpoint.path} joined this service incident",
            data={"child_incident_id": str(child.id), "endpoint_id": str(endpoint.id)},
        )
        await session.flush()
        return parent, "joined"

    cutoff = checked_at - timedelta(seconds=thresholds.group_window_seconds)
    candidates = list(
        (
            await session.execute(
                select(Incident).where(
                    Incident.project_id == endpoint.project_id,
                    Incident.service_id == endpoint.service_id,
                    Incident.is_group.is_(False),
                    Incident.status != "resolved",
                    Incident.severity == "critical",
                    Incident.started_at >= cutoff,
                    Incident.started_at <= checked_at,
                )
            )
        ).scalars().all()
    )
    if len(candidates) >= thresholds.group_threshold:
        service = await session.get(Service, endpoint.service_id)
        service_name = service.name if service is not None else "Service"
        start_values: list[datetime] = []
        for candidate in candidates:
            candidate_start = ensure_utc(candidate.started_at)
            if candidate_start is not None:
                start_values.append(candidate_start)
        started_at = min(start_values) if start_values else checked_at
        parent = Incident(
            project_id=endpoint.project_id,
            service_id=endpoint.service_id,
            title=f"Service outage: {service_name} ({len(candidates)} endpoints)",
            description=f"{len(candidates)} endpoints on {service_name} are failing at the same time.",
            status="ongoing",
            severity="critical",
            is_group=True,
            started_at=started_at,
        )
        session.add(parent)
        await session.flush()
        for candidate in candidates:
            candidate.parent_id = parent.id
        _add_event(
            session,
            parent.id,
            checked_at,
            "grouped",
            f"{len(candidates)} endpoints on {service_name} are failing; grouped to prevent an alert storm.",
            data={"children": [str(c.id) for c in candidates]},
        )
        await session.flush()
        return parent, "group_created"
    return None, "none"


async def _notify_incident(
    session: AsyncSession,
    project: Project,
    endpoint: Endpoint,
    incident: Incident,
    event_type: str,
    settings: Settings,
    checked_at: datetime,
    *,
    summary: str,
    extra: dict[str, Any] | None = None,
    rule_type: str | None = None,
    metric: dict[str, Any] | None = None,
) -> list[AlertDelivery]:
    payload_base: dict[str, Any] = {
        "incident_id": str(incident.id),
        "incident_title": incident.title,
        "summary": summary,
        **(extra or {}),
    }
    return await dispatch_rule_event(
        session,
        project=project,
        endpoint=endpoint,
        event_type=event_type,
        payload_base=payload_base,
        settings=settings,
        now=checked_at,
        incident_id=incident.id,
        dedupe_key=f"{event_type}:{incident.id}",
        rule_type=rule_type or event_type,
        metric=metric,
    )


async def _resolve_incidents_for_endpoint(
    session: AsyncSession,
    project: Project,
    endpoint: Endpoint,
    resolved_at: datetime,
    settings: Settings,
) -> list[AlertDelivery]:
    deliveries: list[AlertDelivery] = []
    open_incidents = await _open_incidents_for_endpoint(session, endpoint.id)
    for incident in open_incidents:
        link = await _link(session, incident.id, endpoint.id)
        link.recovered_at = resolved_at
        _add_event(
            session,
            incident.id,
            resolved_at,
            "recovered",
            f"{endpoint.method} {endpoint.path} recovered after consecutive successful checks.",
            data={"endpoint_id": str(endpoint.id)},
        )
        links = list(
            (
                await session.execute(
                    select(IncidentEndpoint).where(IncidentEndpoint.incident_id == incident.id)
                )
            ).scalars().all()
        )
        if any(item.recovered_at is None for item in links):
            continue
        incident.status = "resolved"
        incident.ended_at = resolved_at
        incident.resolved_at = resolved_at
        _add_event(session, incident.id, resolved_at, "resolved", "Incident resolved automatically after recovery.")
        await session.flush()
        if incident.parent_id is None:
            deliveries += await _notify_incident(
                session,
                project,
                endpoint,
                incident,
                "recovered",
                settings,
                resolved_at,
                summary=f"{endpoint.method} {endpoint.path} recovered. Incident duration: {_duration_text(incident, resolved_at)}.",
                extra={"latency_ms": endpoint.last_latency_ms, "status_code": endpoint.last_status_code},
            )
        else:
            parent = await session.get(Incident, incident.parent_id)
            if parent is not None and parent.status != "resolved":
                children = list(
                    (await session.execute(select(Incident).where(Incident.parent_id == parent.id))).scalars().all()
                )
                if all(child.status == "resolved" for child in children):
                    parent.status = "resolved"
                    parent.ended_at = resolved_at
                    parent.resolved_at = resolved_at
                    _add_event(session, parent.id, resolved_at, "resolved", "All grouped endpoints recovered.")
                    await session.flush()
                    deliveries += await _notify_incident(
                        session,
                        project,
                        endpoint,
                        parent,
                        "recovered",
                        settings,
                        resolved_at,
                        summary=f"{parent.title} resolved. All grouped endpoints recovered.",
                    )
    return deliveries


def _duration_text(incident: Incident, ended_at: datetime) -> str:
    started = ensure_utc(incident.started_at)
    if started is None:
        return "unknown"
    seconds = max(0, int((ended_at - started).total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m {seconds % 60}s"
    hours, rem = divmod(minutes, 60)
    return f"{hours}h {rem}m"


async def _handle_degraded_latency(
    session: AsyncSession,
    project: Project,
    endpoint: Endpoint,
    config: EndpointConfig,
    outcome: CheckOutcome,
    checked_at: datetime,
    settings: Settings,
) -> list[AlertDelivery]:
    # Latency-breaching checks do not count toward the clean-success recovery streak.
    endpoint.consecutive_successes = 0
    open_incidents = await _open_incidents_for_endpoint(session, endpoint.id)
    warning = next((i for i in open_incidents if i.severity == "warning"), None)
    if warning is None:
        warning = await _create_child_incident(
            session,
            endpoint,
            outcome,
            checked_at,
            severity="warning",
            title=f"{endpoint.method} {endpoint.path} is degraded",
            description=f"Latency {outcome.total_ms:.0f} ms exceeded the configured threshold.",
            event_type="degraded",
            event_message=f"Latency threshold breached: {outcome.total_ms:.0f} ms.",
        )
    else:
        _add_event(
            session,
            warning.id,
            checked_at,
            "degraded",
            f"Latency still above threshold: {outcome.total_ms:.0f} ms.",
            data={"latency_ms": outcome.total_ms},
        )
    summary = (
        f"{endpoint.method} {endpoint.path} latency is {outcome.total_ms:.0f} ms"
        + (f" (threshold {config.max_latency_ms} ms)." if config.max_latency_ms else ".")
    )
    return await _notify_incident(
        session,
        project,
        endpoint,
        warning,
        "latency",
        settings,
        checked_at,
        summary=summary,
        extra={
            "latency_ms": outcome.total_ms,
            "max_latency_ms": config.max_latency_ms,
            "latency_exceeded": True,
            "status_code": outcome.status_code,
        },
        rule_type="latency",
        metric={"latency_ms": outcome.total_ms, "latency_exceeded": True},
    )


async def process_check_outcome(
    session: AsyncSession,
    endpoint: Endpoint,
    config: EndpointConfig,
    outcome: CheckOutcome,
    checked_at: datetime,
    *,
    settings: Settings,
    project: Project | None = None,
) -> list[AlertDelivery]:
    """Apply the incident state machine and alert rules to one check outcome."""
    checked_at = ensure_utc(checked_at) or utcnow()
    project = project or await session.get(Project, endpoint.project_id)
    if project is None:
        return []
    in_maintenance, _ = await endpoint_maintenance_state(session, project.id, endpoint, checked_at)
    if in_maintenance:
        return []
    thresholds = await _thresholds(session, project.id, endpoint)
    previous = endpoint.health_state or "unknown"
    deliveries: list[AlertDelivery] = []

    if outcome.success:
        endpoint.consecutive_successes += 1
        endpoint.consecutive_failures = 0
        if previous == "down":
            if endpoint.consecutive_successes < thresholds.recovery:
                endpoint.health_state = "down"
                return await evaluate_metric_rules(session, project, endpoint, outcome, checked_at, settings)
            if outcome.latency_exceeded:
                # Recovery from down, but latency is still breached: recover the downtime incident and open degraded state.
                deliveries += await _resolve_incidents_for_endpoint(session, project, endpoint, checked_at, settings)
                endpoint.health_state = "degraded"
                deliveries += await _handle_degraded_latency(session, project, endpoint, config, outcome, checked_at, settings)
            else:
                endpoint.health_state = "healthy"
                deliveries += await _resolve_incidents_for_endpoint(session, project, endpoint, checked_at, settings)
        elif previous == "degraded":
            if endpoint.consecutive_successes < thresholds.recovery:
                endpoint.health_state = "degraded"
                return await evaluate_metric_rules(session, project, endpoint, outcome, checked_at, settings)
            if outcome.latency_exceeded:
                endpoint.health_state = "degraded"
                deliveries += await _handle_degraded_latency(session, project, endpoint, config, outcome, checked_at, settings)
            else:
                endpoint.health_state = "healthy"
                deliveries += await _resolve_incidents_for_endpoint(session, project, endpoint, checked_at, settings)
        else:
            if outcome.latency_exceeded:
                endpoint.health_state = "degraded"
                deliveries += await _handle_degraded_latency(session, project, endpoint, config, outcome, checked_at, settings)
            else:
                endpoint.health_state = "healthy"
                # If an old warning incident exists without a down state, apply normal recovery threshold.
                open_incidents = await _open_incidents_for_endpoint(session, endpoint.id)
                if open_incidents and endpoint.consecutive_successes >= thresholds.recovery:
                    deliveries += await _resolve_incidents_for_endpoint(session, project, endpoint, checked_at, settings)
        deliveries += await evaluate_metric_rules(session, project, endpoint, outcome, checked_at, settings)
        return deliveries

    # Failure path
    endpoint.consecutive_failures += 1
    endpoint.consecutive_successes = 0
    if endpoint.consecutive_failures < thresholds.failure:
        if previous in {"healthy", "unknown"}:
            endpoint.health_state = "degraded"
        deliveries += await evaluate_metric_rules(session, project, endpoint, outcome, checked_at, settings)
        return deliveries

    endpoint.health_state = "down"
    open_incidents = await _open_incidents_for_endpoint(session, endpoint.id)
    critical = next((i for i in open_incidents if i.severity == "critical"), None)
    if critical is not None:
        link = await _link(session, critical.id, endpoint.id)
        if outcome.error_type and outcome.error_type not in link.error_types:
            link.error_types = [*link.error_types, outcome.error_type]
        _add_event(
            session,
            critical.id,
            checked_at,
            "failure",
            _failure_summary(endpoint, outcome),
            data={
                "endpoint_id": str(endpoint.id),
                "status_code": outcome.status_code,
                "error_type": outcome.error_type,
                "latency_ms": outcome.total_ms,
            },
        )
        deliveries += await evaluate_metric_rules(session, project, endpoint, outcome, checked_at, settings)
        return deliveries

    warning = next((i for i in open_incidents if i.severity == "warning"), None)
    if warning is not None:
        warning.severity = "critical"
        warning.title = f"{endpoint.method} {endpoint.path} is down"
        warning.description = _failure_summary(endpoint, outcome)
        link = await _link(session, warning.id, endpoint.id)
        if outcome.error_type and outcome.error_type not in link.error_types:
            link.error_types = [*link.error_types, outcome.error_type]
        _add_event(
            session,
            warning.id,
            checked_at,
            "escalated",
            f"Degraded endpoint is now down after {endpoint.consecutive_failures} consecutive failures: {_failure_summary(endpoint, outcome)}",
            data={"endpoint_id": str(endpoint.id), "status_code": outcome.status_code, "error_type": outcome.error_type},
        )
        child = warning
    else:
        child = await _create_child_incident(
            session,
            endpoint,
            outcome,
            checked_at,
            severity="critical",
            title=f"{endpoint.method} {endpoint.path} is down",
            description=_failure_summary(endpoint, outcome),
            event_type="detected",
            event_message=f"Endpoint marked down after {endpoint.consecutive_failures} consecutive failures: {_failure_summary(endpoint, outcome)}",
        )

    parent, mode = await _attach_to_group(session, child, endpoint, checked_at, thresholds)
    if mode == "joined":
        pass  # Parent was already announced; no additional alert storm.
    elif mode == "group_created" and parent is not None:
        deliveries += await _notify_incident(
            session,
            project,
            endpoint,
            parent,
            "down",
            settings,
            checked_at,
            summary=f"{parent.title}. Triggered by {endpoint.method} {endpoint.path}: {_failure_summary(endpoint, outcome)}",
            extra={
                "status_code": outcome.status_code,
                "error_type": outcome.error_type,
                "latency_ms": outcome.total_ms,
                "grouped": True,
            },
        )
    else:
        deliveries += await _notify_incident(
            session,
            project,
            endpoint,
            child,
            "down",
            settings,
            checked_at,
            summary=_failure_summary(endpoint, outcome),
            extra={
                "status_code": outcome.status_code,
                "error_type": outcome.error_type,
                "latency_ms": outcome.total_ms,
            },
        )
    deliveries += await evaluate_metric_rules(session, project, endpoint, outcome, checked_at, settings)
    return deliveries
