from __future__ import annotations

import json
import re
import secrets
from typing import Any

from apimon.core.time import isoformat, utcnow
from apimon.discovery.fetcher import SafeFetcher
from apimon.discovery.models import ClusteredEndpoint, DiscoveryOptions
from apimon.discovery.scope import url_origin

SAFE_METHODS = {"GET", "HEAD"}
_PLACEHOLDER = re.compile(r"\{[^}]+\}")
_JSON_CONTENT_HINTS = ("json",)
_API_LIKE = re.compile(r"/(?:api|rest|graphql|gql|v\d+)(?:/|$)", re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")
MAX_SCHEMA_FIELDS = 25


def concrete_probe_path(path: str) -> str:
    """Replace path template placeholders with a harmless sample value."""
    return _PLACEHOLDER.sub("1", path or "/")


def _schema_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unknown"


def schema_fingerprint(payload: Any) -> dict[str, Any]:
    """Small, stable description of a JSON response shape (top two levels)."""
    if isinstance(payload, dict):
        fields: dict[str, Any] = {}
        for key, value in list(payload.items())[:MAX_SCHEMA_FIELDS]:
            entry: dict[str, Any] = {"type": _schema_type(value)}
            if isinstance(value, list) and value:
                first = value[0]
                if isinstance(first, dict):
                    entry["items"] = {
                        str(item_key): _schema_type(item_value)
                        for item_key, item_value in list(first.items())[:MAX_SCHEMA_FIELDS]
                    }
                else:
                    entry["items"] = _schema_type(first)
            elif isinstance(value, dict):
                entry["fields"] = {
                    str(sub_key): _schema_type(sub_value)
                    for sub_key, sub_value in list(value.items())[:MAX_SCHEMA_FIELDS]
                }
            fields[str(key)] = entry
        return {"type": "object", "fields": fields}
    if isinstance(payload, list):
        if payload:
            return {"type": "array", "items": schema_fingerprint(payload[0])}
        return {"type": "array", "items": None}
    return {"type": _schema_type(payload)}


def _soft404_signature(text: str, probe_token: str) -> str:
    normalized = text.replace(probe_token, "__token__")
    return _WHITESPACE.sub(" ", normalized).strip().lower()[:6000]


def _is_html_response(content_type: str, text: str) -> bool:
    lower = (content_type or "").lower()
    if "html" in lower:
        return True
    head = text[:400].lstrip().lower()
    return head.startswith(("<!doctype html", "<html"))


def _baseline_payload(
    *,
    status_code: int | None,
    content_type: str | None,
    latency_ms: float | None,
    body: bytes,
    text: str,
    soft_404: bool,
    source: str,
    error: str | None = None,
    schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    lower_ct = (content_type or "").lower()
    auth_required: bool | None = None
    expected_status: list[int] | None = None
    if status_code is not None:
        if status_code in {401, 403}:
            auth_required = True
        elif 200 <= status_code < 400:
            auth_required = False
            if not soft_404:
                expected_status = [status_code]
    return {
        "source": source,
        "status_code": status_code,
        "content_type": (content_type or "").split(";")[0] or None,
        "latency_ms": round(latency_ms, 3) if latency_ms is not None else None,
        "body_bytes": len(body) if body else None,
        "expected_status": expected_status,
        "auth_required": auth_required,
        "soft_404": soft_404,
        "schema": schema,
        "is_json": any(hint in lower_ct for hint in _JSON_CONTENT_HINTS) or (schema is not None),
        "error": error,
        "checked_at": isoformat(utcnow()),
    }


async def probe_baselines(
    fetcher: SafeFetcher,
    candidates: list[ClusteredEndpoint],
    base_url: str,
    options: DiscoveryOptions,
) -> tuple[dict[tuple[str, str], dict[str, Any]], dict[str, Any]]:
    """Safe GET/HEAD baseline probes for discovered candidates.

    Only GET and HEAD candidates are probed; write methods are never called. A single random
    nonexistent path establishes a soft-404 reference so SPA fallbacks and catch-all pages
    do not get mistaken for working APIs.
    """
    origin = url_origin(base_url) or base_url.rstrip("/")
    stats: dict[str, Any] = {"probed": 0, "skipped_budget": 0, "soft_404": 0, "auth_required": 0}
    results: dict[tuple[str, str], dict[str, Any]] = {}
    if not options.probe:
        return results, stats

    probe_token = secrets.token_hex(10)
    reference_url = f"{origin}/__apimon_soft404_{probe_token}"
    reference = await fetcher.fetch(
        reference_url,
        use_robots=False,
        max_bytes=120_000,
        accept="text/html,application/json,*/*;q=0.5",
    )
    reference_signature: str | None = None
    if reference.error is None and reference.status_code == 200 and reference.content:
        reference_signature = _soft404_signature(reference.text, probe_token)

    eligible: list[ClusteredEndpoint] = []
    for candidate in candidates:
        if candidate.method.upper() not in SAFE_METHODS:
            continue
        # Candidates already observed with a real browser response keep that stronger baseline,
        # but are still probed when they only have static evidence.
        existing = candidate.baseline or {}
        if existing.get("source") == "browser" and existing.get("status_code") is not None:
            results[(candidate.method, candidate.path)] = existing
            continue
        eligible.append(candidate)

    # Prefer high-signal candidates first when the probe budget is tight.
    priority = {
        "openapi": 0,
        "browser": 1,
        "javascript": 1,
        "js_call": 1,
        "form": 2,
        "html-form": 2,
        "link": 3,
        "js_literal": 4,
    }
    eligible.sort(key=lambda item: (priority.get(item.framework or "", 5), item.method != "GET", item.path))

    for candidate in eligible[: max(0, options.max_probes)]:
        concrete = concrete_probe_path(candidate.path)
        url = origin + (concrete if concrete.startswith("/") else "/" + concrete)
        if not fetcher.scope.contains_url(url):
            continue
        response = await fetcher.fetch(
            url,
            max_bytes=400_000,
            accept="application/json,text/html;q=0.6,*/*;q=0.4",
        )
        stats["probed"] += 1
        if response.error is not None:
            baseline = _baseline_payload(
                status_code=response.status_code,
                content_type=response.content_type,
                latency_ms=response.elapsed_ms,
                body=response.content,
                text="",
                soft_404=False,
                source="probe",
                error=response.error,
            )
            results[(candidate.method, candidate.path)] = baseline
            continue
        text = response.text
        content_type = response.content_type
        is_html = _is_html_response(content_type, text)
        soft_404 = False
        if response.status_code == 200 and response.content:
            if reference_signature is not None and _soft404_signature(text, probe_token) == reference_signature:
                soft_404 = True
            elif is_html and (candidate.path.startswith("/") and bool(_API_LIKE.search(candidate.path)) or candidate.framework in {"javascript", "browser", "openapi"}):
                # SPA / catch-all servers often answer unknown API paths with index.html and HTTP 200.
                soft_404 = True
        schema = None
        if response.status_code is not None and 200 <= response.status_code < 300 and response.content and not is_html:
            lower_ct = (content_type or "").lower()
            if "json" in lower_ct or text.lstrip().startswith(("{", "[")):
                try:
                    schema = schema_fingerprint(json.loads(text[:150_000]))
                except Exception:
                    schema = None
        baseline = _baseline_payload(
            status_code=response.status_code,
            content_type=content_type,
            latency_ms=response.elapsed_ms,
            body=response.content,
            text=text,
            soft_404=soft_404,
            source="probe",
            schema=schema,
        )
        if soft_404:
            stats["soft_404"] += 1
            baseline["note"] = "Response matches a soft-404 or single-page-app fallback page"
        if baseline["auth_required"]:
            stats["auth_required"] += 1
        results[(candidate.method, candidate.path)] = baseline

    stats["skipped_budget"] = max(0, len(eligible) - options.max_probes)
    # Preserve browser baselines in the result map too, so callers get one map.
    for candidate in candidates:
        if candidate.method.upper() not in SAFE_METHODS:
            continue
        key = (candidate.method, candidate.path)
        if key not in results and candidate.baseline:
            results[key] = candidate.baseline
    return results, stats
