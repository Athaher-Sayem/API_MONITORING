from __future__ import annotations

import re
from collections import defaultdict
from urllib.parse import parse_qsl

from apimon.discovery.models import ClusteredEndpoint, ObservedEndpoint
from apimon.scanner.extractors_common import normalize_path, path_parameters

VALID_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
PLACEHOLDER_RE = re.compile(r"\{([^}]+)\}")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HEX_RE = re.compile(r"^[0-9a-fA-F]{8,}$")


def _split(path: str) -> list[str]:
    return [segment for segment in (path or "/").split("/") if segment != ""]


def _shape(path: str) -> list[str]:
    segments = _split(path)
    return ["{}" if segment.startswith("{") and segment.endswith("}") else segment for segment in segments]


def _template_matches(template: str, concrete: str) -> bool:
    t_segments = _split(template)
    c_segments = _split(concrete)
    if len(t_segments) != len(c_segments):
        return False
    for template_seg, concrete_seg in zip(t_segments, c_segments, strict=True):
        if template_seg.startswith("{") and template_seg.endswith("}"):
            if not concrete_seg:
                return False
            continue
        if template_seg != concrete_seg:
            return False
    return True


def _looks_like_id(segment: str) -> str | None:
    if not segment or (segment.startswith("{") and segment.endswith("}")):
        return None
    if segment.isdigit() or UUID_RE.match(segment) or DATE_RE.match(segment):
        return "id" if not DATE_RE.match(segment) else "date"
    if HEX_RE.match(segment) and any(ch.isdigit() for ch in segment) and len(segment) >= 10:
        return "id"
    if len(segment) >= 12 and ("-" in segment or "_" in segment) and any(ch.isdigit() for ch in segment):
        return "id"
    return None


def parameterize_path(path: str) -> str:
    normalized = normalize_path(path)
    segments = normalized.split("/")
    output: list[str] = []
    for segment in segments:
        if not segment:
            output.append("")
            continue
        if segment.startswith("{") and segment.endswith("}"):
            output.append(segment)
            continue
        kind = _looks_like_id(segment)
        if kind == "id":
            output.append("{id}")
        elif kind == "date":
            output.append("{date}")
        else:
            output.append(segment)
    result = "/".join(output) or "/"
    return re.sub(r"/{2,}", "/", result)


def _confidence_for(sources: set[str], browser_statuses: list[int], browser_count: int) -> str:
    if "openapi" in sources:
        return "high"
    if "browser" in sources and (len(sources) >= 2 or any(200 <= status < 400 or status in {401, 403} for status in browser_statuses)):
        return "high"
    if "js_call" in sources or ("browser" in sources and browser_count > 0 and browser_statuses):
        return "medium"
    if "form" in sources and any(status == -1 for status in browser_statuses):
        return "medium"
    if len(sources) >= 2:
        return "medium"
    return "low"


def _add_param(parameters: list[dict], seen: set[tuple[str, str]], param: dict) -> None:
    name = str(param.get("name") or "").strip()
    location = str(param.get("in") or "query")
    if not name or (name, location) in seen:
        return
    seen.add((name, location))
    parameters.append(
        {
            **param,
            "name": name,
            "in": location,
            "required": bool(param.get("required", location == "path")),
        }
    )


def cluster_observations(observations: list[ObservedEndpoint]) -> list[ClusteredEndpoint]:
    usable: list[ObservedEndpoint] = []
    for obs in observations:
        method = (obs.method or "GET").upper()
        if method not in VALID_METHODS:
            continue
        path = normalize_path(obs.path or "/")
        usable.append(
            ObservedEndpoint(
                method=method,
                path=path,
                source_type=obs.source_type,
                source_url=obs.source_url,
                snippet=obs.snippet,
                line=obs.line,
                description=obs.description,
                name=obs.name,
                auth_required=obs.auth_required,
                parameters=list(obs.parameters),
                query_keys=list(obs.query_keys),
                body_keys=list(obs.body_keys),
                status_code=obs.status_code,
                content_type=obs.content_type,
                latency_ms=obs.latency_ms,
                framework=obs.framework,
                tags=list(obs.tags),
                concrete_path=obs.concrete_path,
                observed_template=obs.observed_template,
                observed_status=obs.observed_status,
            )
        )
    if not usable:
        return []

    templates_by_method: dict[str, list[str]] = defaultdict(list)
    for obs in usable:
        if PLACEHOLDER_RE.search(obs.path):
            if obs.path not in templates_by_method[obs.method]:
                templates_by_method[obs.method].append(obs.path)
    all_templates = sorted({template for templates in templates_by_method.values() for template in templates}, key=len, reverse=True)

    # First alignment pass: map concrete observations onto known templates (spec/JS/network templates).
    aligned: list[tuple[str, ObservedEndpoint]] = []
    for obs in usable:
        key_path = obs.path
        if obs.source_type != "openapi" and not PLACEHOLDER_RE.search(obs.path):
            candidates = templates_by_method.get(obs.method, [])
            match = next((template for template in candidates if _template_matches(template, obs.path)), None)
            if match is None:
                match = next((template for template in all_templates if _template_matches(template, obs.path)), None)
            if match is not None:
                key_path = match
            else:
                key_path = parameterize_path(obs.path)
        aligned.append((normalize_path(key_path), obs))

    grouped: dict[tuple[str, str], list[ObservedEndpoint]] = defaultdict(list)
    for key_path, obs in aligned:
        grouped[(obs.method, key_path)].append(obs)

    results: list[ClusteredEndpoint] = []
    for (method, path), group in grouped.items():
        sources = {item.source_type for item in group}
        browser_items = [item for item in group if item.source_type == "browser"]
        browser_statuses: list[int] = []
        for item in browser_items:
            status_value = item.status_code if item.status_code is not None else item.observed_status
            if status_value is not None:
                browser_statuses.append(int(status_value))
        confidence = _confidence_for(sources, browser_statuses, len(browser_items))

        parameters: list[dict] = []
        seen_params: set[tuple[str, str]] = set()
        for param in path_parameters(path):
            _add_param(parameters, seen_params, param)
        evidence: list[dict] = []
        seen_evidence: set[tuple] = set()
        tags: list[str] = []
        description: str | None = None
        for item in group:
            for param in item.parameters:
                _add_param(parameters, seen_params, param)
            raw_path = item.path
            if "?" in raw_path:
                for name, _ in parse_qsl(raw_path.split("?", 1)[1], keep_blank_values=True):
                    _add_param(parameters, seen_params, {"name": name, "in": "query", "required": False})
            for name in item.query_keys:
                _add_param(parameters, seen_params, {"name": name, "in": "query", "required": False})
            for name in item.body_keys:
                _add_param(parameters, seen_params, {"name": name, "in": "body", "required": False})
            ev_snippet = (item.snippet or "")[:240]
            ev_status = item.status_code if item.status_code is not None else item.observed_status
            ev = {
                "source_type": item.source_type,
                "source_url": item.source_url,
                "snippet": ev_snippet,
                "line": item.line,
                "status_code": ev_status,
                "content_type": (item.content_type or "").split(";")[0] or None,
            }
            ev_key = (item.source_type, item.source_url, item.line, ev_status, ev_snippet[:80])
            if ev_key not in seen_evidence and len(evidence) < 12:
                seen_evidence.add(ev_key)
                evidence.append(ev)
            for tag in item.tags:
                if tag and tag not in tags:
                    tags.append(tag)
            if description is None and item.description:
                description = item.description
        auth_values = [item.auth_required for item in group if item.auth_required is not None]
        auth_required = True if any(auth_values) else (False if any(item.source_type == "browser" and item.status_code is not None and 200 <= item.status_code < 400 for item in group) else None)
        # Browser-observed status is a strong auth hint.
        if any(item.source_type == "browser" and item.status_code in {401, 403} for item in group):
            auth_required = True
        primary_framework = "openapi" if "openapi" in sources else ("browser" if "browser" in sources else ("html-form" if "form" in sources else ("javascript" if sources & {"js_call", "js_literal"} else "link")))
        baseline: dict | None = None
        if browser_items:
            chosen = browser_items[0]
            status = chosen.status_code if chosen.status_code is not None else chosen.observed_status
            if status is not None:
                baseline = {
                    "status_code": status,
                    "content_type": (chosen.content_type or "").split(";")[0] or None,
                    "source": "browser",
                    "expected_status": [status] if 200 <= status < 400 else None,
                    "auth_required": status in {401, 403},
                }
        results.append(
            ClusteredEndpoint(
                method=method,
                path=path,
                name=None,
                description=description,
                auth_required=auth_required,
                confidence=confidence,
                source_origin="url_discovery",
                tags=tags,
                parameters=parameters,
                evidence=evidence,
                baseline=baseline,
                framework=primary_framework,
            )
        )
    method_order = {"GET": 0, "POST": 1, "PUT": 2, "PATCH": 3, "DELETE": 4, "HEAD": 5, "OPTIONS": 6}
    results.sort(key=lambda item: (item.path, method_order.get(item.method, 9), item.method))
    return results


def derive_group_name(path: str) -> str:
    segments = [segment for segment in _split(path) if not segment.startswith("{")]
    meaningful = [segment for segment in segments if segment.lower() not in {"api", "rest", "graphql", "gql", "v1", "v2", "v3", "v4"} and not re.fullmatch(r"v\d+", segment.lower())]
    return (meaningful[0] if meaningful else "root")[:80]
