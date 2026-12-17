from __future__ import annotations

import pytest

from apimon.core.errors import AppError
from apimon.discovery.baseline import concrete_probe_path, schema_fingerprint
from apimon.discovery.cluster import cluster_observations, derive_group_name, parameterize_path
from apimon.discovery.fetcher import RobotsRules
from apimon.discovery.js_analyzer import analyze_js_text
from apimon.discovery.models import ObservedEndpoint
from apimon.discovery.scope import (
    DiscoveryScope,
    default_scope_for_url,
    html_contains_verification_token,
    normalize_start_url,
)


def test_normalize_start_url_adds_scheme_and_rejects_credentials():
    clean, origin = normalize_start_url("example.com/app?x=1")
    assert clean == "https://example.com/app?x=1"
    assert origin == "https://example.com"
    clean_http, origin_http = normalize_start_url("localhost:8080/")
    assert clean_http == "http://localhost:8080/"
    assert origin_http == "http://localhost:8080"
    with pytest.raises(AppError):
        normalize_start_url("https://user:pass@example.com")
    with pytest.raises(AppError):
        normalize_start_url("ftp://example.com")
    with pytest.raises(AppError):
        normalize_start_url("")


def test_scope_contains_host_and_subdomains():
    scope = default_scope_for_url("https://www.example.com/")
    assert "example.com" in scope.hosts and "www.example.com" in scope.hosts
    assert scope.contains_host("example.com")
    assert scope.contains_host("www.example.com")
    assert not scope.contains_host("api.example.com")
    scope.allow_subdomains = True
    assert scope.contains_host("api.example.com")
    assert not scope.contains_host("evil-example.com")
    assert scope.contains_url("https://api.example.com/v1")
    assert not scope.contains_url("https://example.net/v1")


def test_robots_longest_match_and_html_verification_meta():
    rules = RobotsRules.from_text(
        "User-agent: *\nDisallow: /private\nAllow: /private/public\nDisallow: /tmp\n"
    )
    assert not rules.can_fetch("/private/data")
    assert rules.can_fetch("/private/public/docs")
    assert rules.can_fetch("/api/v1/orders")
    assert not rules.can_fetch("/tmp/file")
    token = "apimon-verify-abc123"
    html = f'<html><head><meta content="{token}" name="apimon-verification"></head></html>'
    assert html_contains_verification_token(html, token)
    assert not html_contains_verification_token(html, "other-token")


def test_js_analyzer_extracts_calls_templates_base_hints_and_filters_noise():
    text = r"""
      const baseURL = '/api/v1';
      async function load(id) {
        const res = await fetch('/api/v1/products/123');
        await axios.post('/api/v1/cart/items', { product_id: 1 });
        await axios({ url: '/api/v1/orders/987', method: 'DELETE' });
        await fetch(`/api/v1/users/${userId}/profile?include=roles`);
        await fetch('/static/logo.png');
        await fetch('https://thirdparty.example/collect');
        return res;
      }
      const routes = { health: '/api/v1/health', page: '/about' };
    """
    scope = DiscoveryScope(hosts=["app.example.com"], verified=True)
    observed = analyze_js_text(text, "https://app.example.com/assets/app.js", "https://app.example.com", scope)
    keys = {(item.method, item.path) for item in observed}
    assert ("GET", "/api/v1/products/123") in keys
    assert ("POST", "/api/v1/cart/items") in keys
    assert ("DELETE", "/api/v1/orders/987") in keys
    assert ("GET", "/api/v1/users/{userId}/profile") in keys
    assert ("GET", "/api/v1/health") in keys
    template = next(item for item in observed if item.path == "/api/v1/users/{userId}/profile")
    assert {param["name"] for param in template.parameters} >= {"userId", "include"}
    assert all("thirdparty" not in item.path and "static" not in item.path for item in observed)


def test_cluster_aligns_concrete_paths_to_templates_and_merges_sources():
    observations = [
        ObservedEndpoint(
            method="GET",
            path="/api/v1/orders/{order_id}",
            source_type="openapi",
            source_url="https://example.com/openapi.json",
            description="Get order",
            parameters=[{"name": "order_id", "in": "path", "required": True}],
        ),
        ObservedEndpoint(
            method="GET",
            path="/api/v1/orders/12345",
            source_type="browser",
            source_url="https://example.com/orders",
            status_code=200,
            content_type="application/json",
            observed_status=200,
        ),
        ObservedEndpoint(
            method="GET",
            path="/api/v1/orders/67890",
            source_type="browser",
            source_url="https://example.com/orders",
            status_code=200,
            content_type="application/json",
            observed_status=200,
        ),
        ObservedEndpoint(
            method="POST",
            path="/api/v1/orders",
            source_type="js_call",
            source_url="https://example.com/assets/app.js",
        ),
    ]
    clustered = cluster_observations(observations)
    by_key = {(item.method, item.path): item for item in clustered}
    assert ("GET", "/api/v1/orders/{order_id}") in by_key
    order = by_key[("GET", "/api/v1/orders/{order_id}")]
    assert order.confidence == "high"
    sources = {entry["source_type"] for entry in order.evidence}
    assert {"openapi", "browser"} <= sources
    assert any(param["name"] == "order_id" and param["in"] == "path" for param in order.parameters)
    assert order.baseline["status_code"] == 200
    assert by_key[("POST", "/api/v1/orders")].confidence == "medium"
    assert parameterize_path("/api/orders/550e8400-e29b-41d4-a716-446655440000") == "/api/orders/{id}"
    assert parameterize_path("/api/reports/2025-01-15") == "/api/reports/{date}"
    assert derive_group_name("/api/v1/orders/{id}/items") == "orders"
    assert concrete_probe_path("/api/v1/orders/{order_id}") == "/api/v1/orders/1"
    schema = schema_fingerprint({"id": 1, "items": [{"sku": "a", "qty": 2}], "meta": {"page": 1}})
    assert schema["type"] == "object"
    assert schema["fields"]["items"]["items"] == {"sku": "string", "qty": "number"}
    assert schema["fields"]["meta"]["fields"]["page"] == "number"
