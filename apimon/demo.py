from __future__ import annotations

import asyncio
import json
import logging
import random
import secrets
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apimon.alerts.defaults import create_default_rules
from apimon.alerts.rules import encrypt_channel_config
from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox
from apimon.core.security.passwords import hash_password
from apimon.core.time import isoformat, utcnow
from apimon.db.models import (
    AlertChannel,
    AlertDelivery,
    AlertRule,
    CheckResult,
    DiscoveryCandidate,
    DiscoveryRun,
    Endpoint,
    EndpointConfig,
    Group,
    Incident,
    IncidentEndpoint,
    IncidentEvent,
    IncidentNote,
    MetricRollup,
    Project,
    Service,
    User,
)
from apimon.monitor.histogram import Histogram
from apimon.monitor.results import store_check_result
from apimon.monitor.runner import CheckOutcome
from apimon.monitor.service import event_payload

logger = logging.getLogger("apimon.demo")

DEMO_EMAIL = "demo@apimon.local"
DEMO_PASSWORD = "demo-account-not-for-login-42"


def _specs() -> list[tuple[str, str, str, str, str, float]]:
    """Return 60 realistic endpoints as (service, group, method, path, name, base_latency_ms)."""
    specs: list[tuple[str, str, str, str, str, float]] = []

    def add(service: str, group: str, method: str, path: str, name: str, latency: float) -> None:
        specs.append((service, group, method, path, name, latency))

    catalog = [
        ("GET", "/api/v1/products", "List products", 78), ("GET", "/api/v1/products/{product_id}", "Get product", 64),
        ("GET", "/api/v1/products/{product_id}/variants", "List product variants", 72), ("GET", "/api/v1/products/{product_id}/reviews", "List product reviews", 88),
        ("POST", "/api/v1/products/{product_id}/reviews", "Create product review", 120), ("GET", "/api/v1/categories", "List categories", 52),
        ("GET", "/api/v1/categories/{category_id}/products", "Products in category", 83), ("GET", "/api/v1/brands", "List brands", 55),
        ("GET", "/api/v1/search", "Search catalog", 310), ("GET", "/api/v1/search/suggestions", "Search suggestions", 145),
        ("GET", "/api/v1/recommendations", "Personalized recommendations", 360), ("GET", "/api/v1/recommendations/trending", "Trending products", 240),
        ("GET", "/api/v1/collections/featured", "Featured collections", 96), ("GET", "/api/v1/collections/{slug}", "Get collection", 84),
        ("POST", "/api/v1/admin/products", "Create product (admin)", 160), ("PUT", "/api/v1/admin/products/{product_id}", "Update product (admin)", 170),
        ("PATCH", "/api/v1/admin/products/{product_id}/price", "Update product price (admin)", 130), ("DELETE", "/api/v1/admin/products/{product_id}", "Archive product (admin)", 140),
        ("GET", "/api/v1/admin/products/low-stock", "Low stock products", 110), ("GET", "/api/v1/currencies", "Supported currencies", 35),
        ("GET", "/api/v1/shipping/zones", "Shipping zones", 60), ("GET", "/api/v1/tax/rates", "Tax rates", 65),
    ]
    orders = [
        ("GET", "/api/v1/cart", "Get cart", 70), ("POST", "/api/v1/cart/items", "Add cart item", 95),
        ("PATCH", "/api/v1/cart/items/{item_id}", "Update cart item", 90), ("DELETE", "/api/v1/cart/items/{item_id}", "Remove cart item", 85),
        ("POST", "/api/v1/cart/coupon", "Apply coupon", 110), ("GET", "/api/v1/orders", "List my orders", 115),
        ("POST", "/api/v1/orders", "Create order", 240), ("GET", "/api/v1/orders/{order_id}", "Get order", 92),
        ("POST", "/api/v1/orders/{order_id}/cancel", "Cancel order", 150), ("GET", "/api/v1/orders/{order_id}/tracking", "Order tracking", 135),
        ("GET", "/api/v1/checkout/session", "Get checkout session", 105), ("POST", "/api/v1/checkout/session", "Start checkout", 190),
        ("POST", "/api/v1/checkout/confirm", "Confirm checkout", 330), ("POST", "/api/v1/payments/intents", "Create payment intent", 390),
        ("GET", "/api/v1/payments/{payment_id}", "Get payment", 87), ("POST", "/api/v1/payments/{payment_id}/refund", "Refund payment", 260),
        ("GET", "/api/v1/shipping/rates", "Shipping rates", 140), ("POST", "/api/v1/returns", "Request return", 175),
        ("GET", "/api/v1/returns/{return_id}", "Get return", 80), ("GET", "/api/v1/promotions/active", "Active promotions", 76),
    ]
    identity = [
        ("POST", "/api/v1/auth/register", "Register account", 210), ("POST", "/api/v1/auth/login", "Sign in", 190),
        ("POST", "/api/v1/auth/refresh", "Refresh session", 45), ("POST", "/api/v1/auth/logout", "Sign out", 40),
        ("POST", "/api/v1/auth/password/forgot", "Request password reset", 160), ("POST", "/api/v1/auth/password/reset", "Reset password", 170),
        ("GET", "/api/v1/me", "Current profile", 58), ("PATCH", "/api/v1/me", "Update profile", 96),
        ("GET", "/api/v1/me/addresses", "List addresses", 62), ("POST", "/api/v1/me/addresses", "Add address", 98),
    ]
    inventory = [
        ("GET", "/api/v1/inventory/availability/{sku}", "SKU availability", 48), ("GET", "/api/v1/inventory/warehouses", "List warehouses", 66),
        ("GET", "/api/v1/inventory/warehouses/{warehouse_id}/stock", "Warehouse stock", 124), ("POST", "/api/v1/inventory/reservations", "Reserve stock", 155),
        ("DELETE", "/api/v1/inventory/reservations/{reservation_id}", "Release reservation", 100), ("GET", "/api/v1/fulfillment/options", "Fulfillment options", 143),
        ("GET", "/api/v1/fulfillment/shipments/{shipment_id}", "Get shipment", 89), ("POST", "/api/v1/fulfillment/shipments", "Create shipment (ops)", 225),
    ]
    for group, items in (("Catalog", catalog), ("Orders", orders), ("Identity", identity), ("Inventory", inventory)):
        service = {"Catalog": "Catalog Service", "Orders": "Orders Service", "Identity": "Identity Service", "Inventory": "Inventory Service"}[group]
        for method, path, name, latency in items:
            add(service, group, method, path, name, latency)
    assert len(specs) == 60
    return specs


def _histogram_for(base: float, count: int, spread: float, rng: random.Random) -> tuple[Histogram, float, float, float]:
    histogram = Histogram()
    samples = [max(4.0, rng.gauss(base, base * spread)) for _ in range(18)]
    weight_each = max(1, count // len(samples))
    for i, ms in enumerate(samples):
        weight = weight_each + (count - weight_each * len(samples) if i == 0 else 0)
        histogram.add(ms, weight)
    return histogram, min(samples), max(samples), sum(samples) / len(samples)


def _rollup_row(endpoint_id, resolution: str, bucket: datetime, count: int, base_latency: float, error_rate: float, rng: random.Random) -> dict:
    histogram, min_ms, max_ms, avg_ms = _histogram_for(base_latency, count, 0.28, rng)
    percentiles = histogram.percentiles()
    errors = int(round(count * error_rate))
    success = max(0, count - errors)
    return {
        "id": uuid4(),
        "endpoint_id": endpoint_id,
        "resolution": resolution,
        "bucket_start": bucket,
        "source": "active",
        "count": count,
        "success_count": success,
        "error_count": errors,
        "min_ms": round(min_ms, 3),
        "avg_ms": round(avg_ms, 3),
        "p50_ms": percentiles["p50_ms"],
        "p90_ms": percentiles["p90_ms"],
        "p95_ms": percentiles["p95_ms"],
        "p99_ms": percentiles["p99_ms"],
        "max_ms": round(max_ms, 3),
        "status_2xx": success,
        "status_3xx": 0,
        "status_4xx": 0,
        "status_5xx": errors,
        "timeout_count": 0,
        "network_error_count": 0,
        "latency_histogram": histogram.to_dict(),
        "updated_at": utcnow(),
    }


async def ensure_demo_seeded(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    box: SecretBox,
) -> None:
    rng = random.Random(20261216)
    now = utcnow().replace(second=0, microsecond=0)
    async with session_factory() as session:
        existing = int((await session.execute(select(func.count()).select_from(Project))).scalar_one())
        if existing > 0:
            return
        logger.info("Seeding APIMon demo dataset")
        user = User(
            email=DEMO_EMAIL,
            name="Demo Owner",
            password_hash=hash_password(DEMO_PASSWORD + secrets.token_hex(8)),
            role="owner",
            is_active=True,
            totp_enabled=False,
        )
        session.add(user)
        project = Project(
            name="Northwind Commerce API",
            repo_url="https://github.com/apimon-demo/northwind-api",
            repo_provider="github",
            default_branch="main",
            base_url="https://api.northwind.example",
            auth_type="bearer",
            auth_config_encrypted=box.encrypt(json.dumps({"token": "demo-api-token"})),
            webhook_secret_encrypted=box.encrypt("demo-webhook-secret"),
            is_demo=True,
        )
        session.add(project)
        await session.flush()

        webhook_config = await encrypt_channel_config(
            box,
            "webhook",
            {
                "url": "https://hooks.example.com/northwind-oncall",
                "method": "POST",
                "headers": {"X-Team": "platform-oncall"},
                "hmac_secret": "demo-hmac-secret",
                "max_attempts": 3,
                "backoff_seconds": 30,
            },
        )
        webhook_channel = AlertChannel(project_id=project.id, name="On-call webhook", channel_type="webhook", config_encrypted=webhook_config, is_enabled=True)
        email_config = await encrypt_channel_config(
            box,
            "email",
            {
                "host": "smtp.northwind.example",
                "port": 587,
                "username": "apimon-alerts",
                "password": "demo-smtp-password",
                "tls_mode": "starttls",
                "from_address": "alerts@northwind.example",
                "to_addresses": ["oncall@northwind.example", "platform-leads@northwind.example"],
            },
        )
        email_channel = AlertChannel(project_id=project.id, name="On-call email", channel_type="email", config_encrypted=email_config, is_enabled=True)
        session.add_all([webhook_channel, email_channel])
        await session.flush()
        rules = await create_default_rules(session, project)
        down_rule = next(r for r in rules if r.rule_type == "down")
        recovered_rule = next(r for r in rules if r.rule_type == "recovered")
        latency_rule = AlertRule(
            project_id=project.id,
            name="Catalog latency above 400ms",
            rule_type="latency",
            severity="warning",
            scope_type="service",
            params={"threshold_ms": 400, "cooldown_minutes": 15},
            channel_ids=[],
            is_enabled=True,
        )
        session.add(latency_rule)
        await session.flush()

        services: dict[str, Service] = {}
        groups: dict[tuple[str, str], Group] = {}
        endpoints: list[Endpoint] = []
        base_latencies: dict[str, float] = {}
        for service_name, group_name, method, path, name, latency in _specs():
            service = services.get(service_name)
            if service is None:
                service = Service(project_id=project.id, name=service_name, base_url="https://api.northwind.example")
                session.add(service)
                await session.flush()
                services[service_name] = service
            group = groups.get((service_name, group_name))
            if group is None:
                group = Group(service_id=service.id, name=group_name.lower())
                session.add(group)
                await session.flush()
                groups[(service_name, group_name)] = group
            safe = method in {"GET", "HEAD"}
            degraded = path in {"/api/v1/search", "/api/v1/recommendations"}
            endpoint = Endpoint(
                project_id=project.id,
                service_id=service.id,
                group_id=group.id,
                method=method,
                path=path,
                name=name,
                description=f"{name} in the Northwind Commerce API ({group_name.lower()} domain).",
                auth_required=path.startswith("/api/v1/me") or path.startswith("/api/v1/admin") or path.startswith("/api/v1/orders"),
                source_file=f"app/{group_name.lower()}/routes.py",
                source_line=rng.randint(12, 180),
                framework="fastapi",
                confidence="high" if rng.random() > 0.12 else "medium",
                tags=[group_name.lower(), service_name.split()[0].lower()],
                parameters=[{"name": "id", "in": "path", "required": True}] if "{" in path else [],
                related_tables=[group_name.lower() + "_items"] if rng.random() > 0.55 else [],
                source_origin="spec+code" if rng.random() > 0.35 else "code",
                is_manual=False,
                health_state="degraded" if degraded else ("healthy" if safe else "unknown"),
                last_status_code=200 if safe else None,
                last_latency_ms=round(latency * 3.4, 1) if degraded else (round(latency * rng.uniform(0.85, 1.2), 1) if safe else None),
                last_checked_at=(now - timedelta(seconds=rng.randint(10, 180))) if safe else None,
                consecutive_successes=rng.randint(40, 300) if safe and not degraded else 0,
                consecutive_failures=0,
            )
            session.add(endpoint)
            await session.flush()
            config = EndpointConfig(
                endpoint_id=endpoint.id,
                timeout_s=10.0,
                interval_s=60,
                expected_status=[200, 201] if method == "POST" else [200],
                assertions=[{"type": "contains", "value": "id"}] if path == "/api/v1/products" else [],
                max_latency_ms=800 if group_name == "Catalog" and safe else None,
                follow_redirects=False,
                region_label="us-east",
                is_paused=not safe,
                safety_acknowledged=False,
                next_run_at=None,
                last_run_at=endpoint.last_checked_at,
            )
            session.add(config)
            endpoints.append(endpoint)
            base_latencies[str(endpoint.id)] = latency
        await session.flush()

        active = [e for e in endpoints if e.method not in {"POST", "PUT", "PATCH", "DELETE"}]
        degraded_endpoints = [e for e in active if e.health_state == "degraded"]

        # Incidents: one ongoing warning for degraded catalog search/recommendations, four resolved outages in the past 30 days.
        incident = Incident(
            project_id=project.id,
            service_id=services["Catalog Service"].id,
            title="Catalog search latency degraded",
            description="p95 latency for search and recommendations is above the 400 ms objective on catalog-svc-3.",
            status="ongoing",
            severity="warning",
            is_group=False,
            started_at=now - timedelta(minutes=42),
        )
        session.add(incident)
        await session.flush()
        for ep in degraded_endpoints:
            session.add(IncidentEndpoint(incident_id=incident.id, endpoint_id=ep.id, first_failure_at=incident.started_at, error_types=["latency"]))
        session.add_all(
            [
                IncidentEvent(incident_id=incident.id, at=incident.started_at, event_type="degraded", message="Latency threshold breached: 1,180 ms (objective 800 ms).", data={"latency_ms": 1180}),
                IncidentEvent(incident_id=incident.id, at=incident.started_at + timedelta(minutes=3), event_type="note", message="Platform on-call added a note.", actor_user_id=user.id),
            ]
        )
        session.add(IncidentNote(incident_id=incident.id, user_id=user.id, body="Search index rebuild is running on catalog-svc-3. Expect elevated latency for ~30 more minutes; no customer-facing errors observed.", created_at=incident.started_at + timedelta(minutes=3)))
        await session.flush()

        resolved_specs = [
            ("Order tracking provider timeouts", "Orders Service", "/api/v1/orders/{order_id}/tracking", "critical", 6, 48, 240, ["timeout"]),
            ("Payment lookup returning 500s", "Orders Service", "/api/v1/payments/{payment_id}", "critical", 13, 95, 420, ["unexpected_status"]),
            ("Catalog database failover", "Catalog Service", "/api/v1/products", "critical", 19, 70, 260, ["connection_refused"]),
            ("Profile endpoint elevated latency", "Identity Service", "/api/v1/me", "warning", 25, 10, 880, ["latency"]),
        ]
        resolved_incidents: list[Incident] = []
        for title, service_name, path, severity, days_ago, start_minutes, duration_minutes, errors in resolved_specs:
            ep = next(
                e
                for e in active
                if e.path == path and e.service_id == services[service_name].id
            )
            started = now - timedelta(days=days_ago) - timedelta(minutes=start_minutes)
            ended = started + timedelta(minutes=duration_minutes)
            past = Incident(
                project_id=project.id,
                service_id=services[service_name].id,
                title=title,
                description=f"{ep.method} {ep.path} failed repeatedly and triggered the on-call rotation.",
                status="resolved",
                severity=severity,
                started_at=started,
                ended_at=ended,
                acknowledged_at=started + timedelta(minutes=4),
                resolved_at=ended,
            )
            session.add(past)
            await session.flush()
            session.add(IncidentEndpoint(incident_id=past.id, endpoint_id=ep.id, first_failure_at=started, recovered_at=ended, error_types=errors))
            session.add_all(
                [
                    IncidentEvent(incident_id=past.id, at=started, event_type="detected", message=f"Endpoint marked down after 2 consecutive failures ({errors[0]}).", data={"endpoint_id": str(ep.id)}),
                    IncidentEvent(incident_id=past.id, at=started + timedelta(minutes=4), event_type="acknowledged", message="On-call engineer acknowledged the incident.", actor_user_id=user.id),
                    IncidentEvent(incident_id=past.id, at=ended, event_type="recovered", message="Endpoint recovered after consecutive successful checks."),
                    IncidentEvent(incident_id=past.id, at=ended, event_type="resolved", message="Incident resolved automatically after recovery."),
                ]
            )
            resolved_incidents.append(past)
        await session.flush()

        # Delivery history for resolved incidents and the ongoing warning.
        deliveries: list[dict] = []
        base_delivery_time = now - timedelta(hours=2)
        for index, (channel, rule, event_type, severity, status, attempts, error, response_status) in enumerate(
            [
                (webhook_channel, down_rule, "down", "critical", "sent", 1, None, 200),
                (email_channel, down_rule, "down", "critical", "sent", 1, None, 250),
                (webhook_channel, recovered_rule, "recovered", "info", "sent", 1, None, 200),
                (email_channel, recovered_rule, "recovered", "info", "sent", 1, None, 250),
                (webhook_channel, down_rule, "down", "critical", "sent", 2, "Webhook returned HTTP 503", 200),
                (webhook_channel, latency_rule, "latency", "warning", "sent", 1, None, 200),
                (email_channel, latency_rule, "latency", "warning", "failed", 3, "SMTP connection timed out", None),
            ]
        ):
            created = base_delivery_time - timedelta(hours=index * 3 + 1)
            deliveries.append(
                {
                    "id": uuid4(),
                    "rule_id": rule.id,
                    "incident_id": (incident.id if event_type == "latency" else resolved_incidents[index % len(resolved_incidents)].id),
                    "endpoint_id": degraded_endpoints[0].id if event_type == "latency" else active[index % len(active)].id,
                    "channel_id": channel.id,
                    "event_type": event_type,
                    "severity": severity,
                    "status": status,
                    "attempts": attempts,
                    "last_error": error,
                    "payload": {"event": event_type, "severity": severity, "summary": "Demo alert delivery", "endpoint": {"method": "GET", "path": "/api/v1/search"}, "occurred_at": created.isoformat()},
                    "response_status": response_status,
                    "next_attempt_at": None,
                    "sent_at": created + timedelta(seconds=2) if status == "sent" else None,
                    "created_at": created,
                }
            )
        await session.execute(insert(AlertDelivery), deliveries)

        # Rollups: 30 days of daily, 48 hours of hourly, 60 minutes of per-minute data for active endpoints.
        rollup_rows: list[dict] = []
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        hour_start = now.replace(minute=0, second=0, microsecond=0)
        for endpoint in active:
            base = base_latencies[str(endpoint.id)]
            degraded = endpoint.health_state == "degraded"
            for day_offset in range(0, 30):
                bucket = day_start - timedelta(days=day_offset)
                count = rng.randint(900, 3200) if day_offset > 0 else rng.randint(250, 600)
                error_rate = 0.0035 if day_offset in (6, 13, 19) else 0.0005
                latency = base * (1.8 if degraded and day_offset <= 1 else 1.0)
                rollup_rows.append(_rollup_row(endpoint.id, "1d", bucket, count, latency, error_rate, rng))
            for hour_offset in range(0, 48):
                bucket = hour_start - timedelta(hours=hour_offset)
                count = rng.randint(45, 190) if hour_offset > 0 else rng.randint(10, 40)
                error_rate = 0.028 if hour_offset == 13 else 0.001
                latency = base * (2.6 if degraded and hour_offset <= 1 else 1.0)
                rollup_rows.append(_rollup_row(endpoint.id, "1h", bucket, count, latency, error_rate, rng))
            for minute_offset in range(0, 60):
                bucket = now.replace(second=0, microsecond=0) - timedelta(minutes=minute_offset)
                count = rng.randint(2, 9)
                latency = base * (3.4 if degraded else rng.uniform(0.9, 1.15))
                rollup_rows.append(_rollup_row(endpoint.id, "1m", bucket, count, latency, 0.0, rng))
        await session.execute(insert(MetricRollup), rollup_rows)

        # Recent raw results for request history.
        for endpoint in active:
            base = base_latencies[str(endpoint.id)]
            degraded = endpoint.health_state == "degraded"
            for index in range(10):
                checked = now - timedelta(minutes=index * 7 + rng.randint(1, 5))
                latency = base * (3.3 if degraded else rng.uniform(0.85, 1.25)) + rng.uniform(1, 12)
                status_code = 200
                error_type = None
                error_message = None
                snippet = None
                if index == 6 and endpoint.path in {"/api/v1/search"}:
                    status_code = 503
                    error_type = "unexpected_status"
                    error_message = "Expected status [200], got 503"
                    snippet = '{"error":"search index temporarily unavailable"}'
                outcome = CheckOutcome(
                    total_ms=round(latency, 3),
                    dns_ms=round(rng.uniform(0.4, 2.5), 3),
                    connect_ms=round(rng.uniform(1.0, 9.0), 3),
                    tls_ms=round(rng.uniform(4.0, 22.0), 3),
                    ttfb_ms=round(latency * 0.82, 3),
                    transfer_ms=round(latency * 0.12, 3),
                    status_code=status_code,
                    response_size=rng.randint(240, 8200),
                    error_type=error_type,
                    error_message=error_message,
                    assertion_failures=[],
                    response_headers={"content-type": "application/json", "cache-control": "no-store", "x-request-id": uuid4().hex[:12]},
                    body_snippet=snippet,
                    success=error_type is None,
                )
                session.add(
                    CheckResult(
                        endpoint_id=endpoint.id,
                        source="active",
                        checked_at=checked,
                        total_ms=outcome.total_ms,
                        dns_ms=outcome.dns_ms,
                        connect_ms=outcome.connect_ms,
                        tls_ms=outcome.tls_ms,
                        ttfb_ms=outcome.ttfb_ms,
                        transfer_ms=outcome.transfer_ms,
                        status_code=status_code,
                        response_size=outcome.response_size,
                        error_type=error_type,
                        error_message=error_message,
                        assertion_failures=[],
                        response_headers=outcome.response_headers,
                        body_snippet=snippet,
                        request_method=endpoint.method,
                        request_path=endpoint.path,
                    )
                )
        await _seed_demo_discovery(session, project, endpoints, now)
        await session.commit()
        logger.info("Demo dataset ready: 4 services, %d endpoints, %d rollups", len(endpoints), len(rollup_rows))


async def _seed_demo_discovery(session: AsyncSession, project: Project, endpoints: list[Endpoint], now: datetime) -> None:
    from apimon.discovery.scope import DiscoveryScope, save_scope

    scope = DiscoveryScope(
        hosts=["api.northwind.example"],
        verified=True,
        verification_token="apimon-verify-demo-northwind",
        verified_at=isoformat(now),
        verification_method="demo_mode",
        schedule_enabled=True,
        schedule_interval_hours=24,
    )
    await save_scope(session, project.id, scope)
    started = now - timedelta(minutes=12)
    finished = started + timedelta(seconds=14)
    existing_by_key = {(endpoint.method, endpoint.path): endpoint for endpoint in endpoints}
    evidence_openapi = {
        "source_type": "openapi",
        "source_url": "https://api.northwind.example/openapi.json",
        "snippet": "OpenAPI operation from /openapi.json",
    }
    evidence_probe = {
        "source_type": "probe",
        "source_url": "https://api.northwind.example/api/v1/reviews",
        "snippet": "GET /api/v1/reviews → HTTP 200 application/json",
        "status_code": 200,
        "content_type": "application/json",
        "latency_ms": 84.5,
    }
    schema_list = {
        "type": "object",
        "fields": {
            "items": {"type": "array", "items": {"id": "string", "rating": "number", "body": "string"}},
            "total": {"type": "number"},
        },
    }
    baseline_ok = {
        "source": "probe",
        "status_code": 200,
        "content_type": "application/json",
        "latency_ms": 84.5,
        "body_bytes": 640,
        "expected_status": [200],
        "auth_required": False,
        "soft_404": False,
        "schema": schema_list,
        "is_json": True,
        "error": None,
        "checked_at": isoformat(finished),
    }
    baseline_auth = {
        **baseline_ok,
        "status_code": 401,
        "expected_status": None,
        "auth_required": True,
        "schema": None,
    }
    run = DiscoveryRun(
        project_id=project.id,
        start_url="https://api.northwind.example/",
        base_url="https://api.northwind.example",
        mode="auto",
        status="completed",
        stats={
            "trigger": "manual",
            "options": {"mode": "auto", "probe": True, "max_pages": 8, "max_scripts": 20},
            "mode_requested": "auto",
            "mode_used": "browser+static+js",
            "scope_verified": True,
            "pages_fetched": 6,
            "specs_found": 1,
            "bundles_analyzed": 4,
            "browser_used": True,
            "browser_pages": 4,
            "observations": 26,
            "baseline": {"probed": 6, "skipped_budget": 0, "soft_404": 0, "auth_required": 1},
            "sources": {"openapi": 7, "probe": 6, "js_call": 3, "browser": 4, "link": 1},
            "by_confidence": {"high": 4, "medium": 2, "low": 1},
            "auth_required": 1,
            "soft_404": 0,
            "candidates": 7,
            "changes": {"added": 5, "changed": 0, "unchanged": 2, "removed": 0},
            "duration_ms": 14100.0,
            "progress": {"stage": "completed", "percent": 100, "message": "Discovery complete"},
        },
        warnings=[],
        discovered_count=7,
        applied_count=2,
        created_at=started,
        started_at=started,
        finished_at=finished,
    )
    session.add(run)
    await session.flush()

    def add_candidate(
        method: str,
        path: str,
        *,
        description: str,
        confidence: str,
        change_type: str,
        evidence: list[dict],
        baseline: dict | None,
        tags: list[str],
        parameters: list[dict] | None = None,
        auth_required: bool | None = None,
        approval_status: str,
        existing: Endpoint | None = None,
    ) -> None:
        session.add(
            DiscoveryCandidate(
                run_id=run.id,
                project_id=project.id,
                method=method,
                path=path,
                description=description,
                auth_required=auth_required,
                confidence=confidence,
                source_origin="url_discovery",
                tags=tags,
                parameters=parameters or [],
                evidence=evidence,
                baseline=baseline,
                change_type=change_type,
                existing_endpoint_id=existing.id if existing is not None else None,
                approval_status=approval_status,
            )
        )

    add_candidate(
        "GET",
        "/api/v1/products",
        description="List products",
        confidence="high",
        change_type="unchanged",
        evidence=[evidence_openapi],
        baseline=baseline_ok,
        tags=["catalog"],
        parameters=[{"name": "page", "in": "query", "required": False}],
        auth_required=False,
        approval_status="monitored",
        existing=existing_by_key.get(("GET", "/api/v1/products")),
    )
    add_candidate(
        "GET",
        "/api/v1/products/{product_id}",
        description="Get product",
        confidence="high",
        change_type="unchanged",
        evidence=[evidence_openapi],
        baseline=baseline_ok,
        tags=["catalog"],
        parameters=[{"name": "product_id", "in": "path", "required": True}],
        auth_required=False,
        approval_status="monitored",
        existing=existing_by_key.get(("GET", "/api/v1/products/{product_id}")),
    )
    add_candidate(
        "GET",
        "/api/v1/reviews",
        description="List product reviews",
        confidence="high",
        change_type="added",
        evidence=[evidence_openapi, evidence_probe],
        baseline=baseline_ok,
        tags=["reviews", "catalog"],
        parameters=[
            {"name": "product_id", "in": "query", "required": True},
            {"name": "page", "in": "query", "required": False},
        ],
        auth_required=False,
        approval_status="pending",
    )
    add_candidate(
        "GET",
        "/api/v1/reviews/{review_id}",
        description="Get review thread",
        confidence="high",
        change_type="added",
        evidence=[evidence_openapi, {**evidence_probe, "source_url": "https://api.northwind.example/api/v1/reviews/1"}],
        baseline={**baseline_ok, "latency_ms": 62.1},
        tags=["reviews"],
        parameters=[{"name": "review_id", "in": "path", "required": True}],
        auth_required=False,
        approval_status="pending",
    )
    add_candidate(
        "GET",
        "/api/v1/wishlist",
        description="Customer wishlist",
        confidence="medium",
        change_type="added",
        evidence=[
            {
                "source_type": "js_call",
                "source_url": "https://api.northwind.example/assets/storefront.js",
                "snippet": "await client.get('/api/v1/wishlist', { withCredentials: true })",
                "line": 412,
            },
            {**evidence_probe, "source_url": "https://api.northwind.example/api/v1/wishlist", "status_code": 401},
        ],
        baseline=baseline_auth,
        tags=["javascript", "wishlist"],
        auth_required=True,
        approval_status="pending",
    )
    add_candidate(
        "POST",
        "/api/v1/reviews/{review_id}/helpful",
        description="Mark review helpful",
        confidence="medium",
        change_type="added",
        evidence=[
            {
                "source_type": "js_call",
                "source_url": "https://api.northwind.example/assets/storefront.js",
                "snippet": "axios.post(`/api/v1/reviews/${reviewId}/helpful`)",
                "line": 588,
            }
        ],
        baseline=None,
        tags=["javascript", "reviews"],
        parameters=[{"name": "review_id", "in": "path", "required": True}],
        auth_required=True,
        approval_status="pending",
    )
    add_candidate(
        "GET",
        "/api/v1/checkout/options",
        description="Checkout options",
        confidence="low",
        change_type="added",
        evidence=[
            {
                "source_type": "link",
                "source_url": "https://api.northwind.example/docs",
                "snippet": "/api/v1/checkout/options",
            },
            {**evidence_probe, "source_url": "https://api.northwind.example/api/v1/checkout/options"},
        ],
        baseline={**baseline_ok, "latency_ms": 41.9},
        tags=["link", "checkout"],
        auth_required=False,
        approval_status="pending",
    )


async def demo_simulator_loop(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    event_bus,
    stop_event: asyncio.Event,
) -> None:
    """Continuously adds realistic synthetic check results in demo mode."""
    rng = random.Random()
    while not stop_event.is_set():
        try:
            async with session_factory() as session:
                rows = (
                    await session.execute(
                        select(Endpoint, EndpointConfig, Project, Service)
                        .join(EndpointConfig, EndpointConfig.endpoint_id == Endpoint.id)
                        .join(Project, Project.id == Endpoint.project_id)
                        .join(Service, Service.id == Endpoint.service_id)
                        .where(Project.is_demo.is_(True), Endpoint.deleted_at.is_(None), EndpointConfig.is_paused.is_(False))
                    )
                ).all()
                if rows:
                    sample = rng.sample(rows, k=min(3, len(rows)))
                    for endpoint, config, _project, _service in sample:
                        degraded = endpoint.path in {"/api/v1/search", "/api/v1/recommendations"}
                        base = 90.0 if not degraded else 340.0
                        latency = round(base * rng.uniform(0.85, 1.22), 2)
                        now = utcnow()
                        outcome = CheckOutcome(
                            total_ms=latency,
                            dns_ms=round(rng.uniform(0.3, 2.0), 3),
                            connect_ms=round(rng.uniform(1.0, 8.0), 3),
                            tls_ms=round(rng.uniform(4.0, 20.0), 3),
                            ttfb_ms=round(latency * 0.82, 3),
                            transfer_ms=round(latency * 0.12, 3),
                            status_code=200,
                            response_size=rng.randint(300, 7000),
                            error_type=None,
                            error_message=None,
                            assertion_failures=[],
                            response_headers={"content-type": "application/json", "x-demo": "true"},
                            body_snippet=None,
                            success=True,
                        )
                        endpoint.last_status_code = 200
                        endpoint.last_latency_ms = latency
                        endpoint.last_checked_at = now
                        endpoint.consecutive_successes += 1
                        config.last_run_at = now
                        result = await store_check_result(
                            session,
                            endpoint.id,
                            outcome,
                            checked_at=now,
                            request_method=endpoint.method,
                            request_path=endpoint.path,
                            endpoint=None,
                        )
                        await session.flush()
                        await event_bus.publish(event_payload(endpoint, outcome, result))
                    await session.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Demo simulator tick failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=3.0)
        except TimeoutError:
            continue
