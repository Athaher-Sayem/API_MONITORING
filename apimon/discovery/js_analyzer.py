from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urljoin, urlsplit

from apimon.discovery.fetcher import SafeFetcher
from apimon.discovery.models import DiscoveryOptions, ObservedEndpoint
from apimon.discovery.scope import DiscoveryScope, url_origin
from apimon.scanner.extractors_common import normalize_path

_CALL_PATTERN = re.compile(
    r"""(?P<callee>\b(?:axios(?:\s*\.\s*(?P<axios_method>get|post|put|patch|delete|head|options))?|fetch|[A-Za-z_$][\w$]*\s*\.\s*(?P<object_method>get|post|put|patch|delete|head|options)|request|apiRequest|httpRequest))\s*\(\s*(?P<quote>['"`])(?P<raw>(?:\\.|(?!(?P=quote)).){1,320}?)(?P=quote)""",
    re.DOTALL | re.IGNORECASE,
)
_AXIOS_OBJECT_PATTERN = re.compile(
    r"""\baxios\s*\(\s*\{(?P<body>[^{}]{0,600}?)\}\s*\)""",
    re.DOTALL,
)
_AXIOS_URL_PATTERN = re.compile(r"""\burl\s*:\s*(?P<quote>['"`])(?P<raw>(?:\\.|(?!(?P=quote)).){1,320}?)(?P=quote)""", re.DOTALL)
_AXIOS_METHOD_PATTERN = re.compile(r"""\bmethod\s*:\s*['"](GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)['"]""", re.IGNORECASE)
_LITERAL_PATTERN = re.compile(
    r"""(?P<quote>['"`])(?P<raw>/[A-Za-z0-9_\-./{}$:~]+(?:\?[^'"`\s\\]{0,200})?)(?P=quote)""",
)
_BASE_HINT_PATTERN = re.compile(
    r"""(?:baseURL|baseUrl|API_BASE|API_URL|API_BASE_URL|apiBase|VITE_API_URL|NEXT_PUBLIC_API_URL|REACT_APP_API_URL)\s*[:=]\s*(?P<quote>['"`])(?P<raw>[^'"`]{1,200})(?P=quote)"""
)
_TEMPLATE_EXPR = re.compile(r"\$\{[^}]+\}")
_STATIC_EXTENSIONS = (
    ".js", ".mjs", ".css", ".map", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".woff", ".woff2",
    ".ttf", ".otf", ".eot", ".mp4", ".mp3", ".wav", ".pdf", ".zip", ".html", ".htm", ".txt", ".xml",
)
_STATIC_PREFIXES = ("/static/", "/assets/", "/images/", "/img/", "/fonts/", "/_next/static/", "/cdn-cgi/", "/node_modules/")
_API_PATH_PATTERN = re.compile(r"/(?:api|rest|graphql|gql|v\d+)(?:/|$)", re.IGNORECASE)
_CALLEE_HINT = re.compile(r"(?:^|\.)(?:fetch|axios|api|client|http|request|apirequest|httprequest)(?:\.|$)", re.IGNORECASE)


@dataclass
class JsAnalysisResult:
    observed: list[ObservedEndpoint] = field(default_factory=list)
    bundles_analyzed: int = 0
    warnings: list[str] = field(default_factory=list)


def _line_number(text: str, position: int) -> int:
    return text.count("\n", 0, position) + 1


def _placeholder_name(expression: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_]", "", expression.replace("${", "").replace("}", ""))
    if not name or name.isdigit():
        return "id"
    return name[0].lower() + name[1:] if name[0].isupper() else name


def _raw_to_template(raw: str) -> str:
    def replace(match: re.Match[str]) -> str:
        return "{" + _placeholder_name(match.group(0)) + "}"

    return _TEMPLATE_EXPR.sub(replace, raw)


def _call_option_method(text: str, start: int) -> str | None:
    """Find a `method: 'POST'` option inside the same call expression following a URL literal."""
    depth = 0
    index = start
    limit = min(len(text), start + 500)
    while index < limit:
        char = text[index]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif char == ";" and depth == 0:
            break
        index += 1
    tail = text[start:index]
    match = re.search(r"""\bmethod\s*:\s*['"](GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)['"]""", tail, re.IGNORECASE)
    return match.group(1).upper() if match else None


def _is_usable_path(path: str, *, strict_literal: bool) -> bool:
    if not path or path == "/":
        return False
    lower = path.lower()
    if lower.startswith(_STATIC_PREFIXES) or lower.endswith(_STATIC_EXTENSIONS):
        return False
    if strict_literal:
        return bool(_API_PATH_PATTERN.search(path)) or bool(re.search(r"\{[A-Za-z_]\w*\}", path))
    return True


def _resolve_raw(raw: str, base_url: str, scope: DiscoveryScope, base_hints: list[str]) -> tuple[str | None, bool]:
    """Resolve a JS string to an in-scope template path. Returns (path, is_template)."""
    template = _raw_to_template(raw.strip())
    is_template = "{" in template and "}" in template
    if not template:
        return None, False
    if template.startswith(("http://", "https://")):
        absolute = template
    elif template.startswith("//"):
        return None, is_template
    elif template.startswith("/"):
        absolute = urljoin(base_url, template)
    else:
        if not base_hints:
            return None, is_template
        absolute = None
        for hint in base_hints:
            joined = urljoin(hint.rstrip("/") + "/", template)
            if scope.contains_url(joined):
                absolute = joined
                break
        if absolute is None:
            return None, is_template
    try:
        parsed = urlsplit(absolute)
    except ValueError:
        return None, is_template
    if parsed.scheme not in {"http", "https"} or not scope.contains_host(parsed.hostname or ""):
        return None, is_template
    path = normalize_path(parsed.path or "/")
    query = parsed.query
    if query and not is_template:
        # Keep query key names out of the path; path stays clean.
        pass
    return (path + (("?" + query) if query else "")), is_template


def _split_path_and_query(value: str) -> tuple[str, str]:
    if "?" in value:
        path, query = value.split("?", 1)
        return path, query
    return value, ""


def _parameters_for(path: str, query: str, body_keys: list[str] | None = None) -> list[dict]:
    parameters: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for match in re.finditer(r"\{([A-Za-z_]\w*)\}", path):
        key = (match.group(1), "path")
        if key not in seen:
            seen.add(key)
            parameters.append({"name": match.group(1), "in": "path", "required": True})
    for name, _value in parse_qsl(query, keep_blank_values=True):
        key = (name, "query")
        if name and key not in seen:
            seen.add(key)
            parameters.append({"name": name, "in": "query", "required": False})
    for name in body_keys or []:
        key = (name, "body")
        if name and key not in seen:
            seen.add(key)
            parameters.append({"name": name, "in": "body", "required": False})
    return parameters


def _base_hints(text: str, base_url: str, scope: DiscoveryScope) -> list[str]:
    hints: list[str] = []
    for match in _BASE_HINT_PATTERN.finditer(text):
        raw = match.group("raw").strip()
        if not raw or "${" in raw:
            continue
        absolute = urljoin(base_url, raw)
        if scope.contains_url(absolute):
            hints.append(url_origin(absolute) + (urlsplit(absolute).path.rstrip("/") or ""))
    return list(dict.fromkeys(hints))


def analyze_js_text(text: str, source_url: str, base_url: str, scope: DiscoveryScope) -> list[ObservedEndpoint]:
    if not text:
        return []
    base_hints = _base_hints(text, base_url, scope)
    hint_paths = {urlsplit(hint).path.rstrip("/") or "/" for hint in base_hints}
    hint_paths.update({"/api", "/api/v1", "/api/v2", "/v1", "/v2"})
    observed: list[ObservedEndpoint] = []
    seen_calls: set[tuple[str, str]] = set()
    call_spans: list[tuple[int, int]] = []

    def add_candidate(method: str, raw: str, position: int, confidence: str, source_type: str) -> None:
        resolved, is_template = _resolve_raw(raw, base_url, scope, base_hints)
        if not resolved:
            return
        path, query = _split_path_and_query(resolved)
        if source_type == "js_literal" and (path.rstrip("/") or "/") in hint_paths:
            return
        strict = confidence == "low"
        if not _is_usable_path(path, strict_literal=strict):
            return
        if not is_template and "." in path.rsplit("/", 1)[-1] and not path.lower().endswith(".json"):
            return
        method = method.upper()
        if path.lower().endswith(("/graphql", "/gql")):
            method = "POST" if method == "GET" and source_type == "js_literal" else method
        key = (method, path)
        if key in seen_calls:
            return
        seen_calls.add(key)
        snippet = text[max(0, position - 30) : position + min(len(raw) + 80, 240)].replace("\n", " ").strip()
        observed.append(
            ObservedEndpoint(
                method=method,
                path=path,
                source_type=source_type,
                source_url=source_url,
                snippet=snippet[:260],
                line=_line_number(text, position),
                description=None,
                parameters=_parameters_for(path, query),
                query_keys=[name for name, _ in parse_qsl(query, keep_blank_values=True)],
                concrete_path=None,
                observed_template=is_template or "{" in path,
                tags=["javascript"],
            )
        )

    # fetch(...) / axios.get(...) / api.post(...) / client.get(...) style calls
    for match in _CALL_PATTERN.finditer(text):
        raw = match.group("raw").strip()
        if not raw or any(ch in raw for ch in ("\n", "\r")):
            # Template literals can be multi-line but plain newlines in a URL are not useful.
            if "${" not in raw:
                continue
        callee = match.group("callee").strip()
        raw_for_check = _raw_to_template(raw)
        resolved, _ = _resolve_raw(raw, base_url, scope, base_hints)
        if not resolved:
            continue
        path_only, _query = _split_path_and_query(resolved)
        named_method = (match.group("axios_method") or match.group("object_method") or "").upper()
        callee_is_api_hint = bool(_CALLEE_HINT.search(callee))
        looks_api = bool(_API_PATH_PATTERN.search(path_only)) or "{" in path_only or path_only.lower().endswith((".json", "/graphql", "/gql"))
        if named_method and not (callee_is_api_hint or looks_api):
            continue
        if not looks_api and not callee_is_api_hint:
            continue
        if not _is_usable_path(path_only, strict_literal=not callee_is_api_hint):
            if not looks_api:
                continue
            if path_only.lower().startswith(_STATIC_PREFIXES) or path_only.lower().endswith(_STATIC_EXTENSIONS):
                continue
        method = named_method or _call_option_method(text, match.end()) or "GET"
        _ = raw_for_check
        call_spans.append((match.start(), match.end()))
        add_candidate(method, raw, match.start(), "medium", "js_call")

    # axios({ url: '/api/...', method: 'POST' })
    for match in _AXIOS_OBJECT_PATTERN.finditer(text):
        body = match.group("body")
        url_match = _AXIOS_URL_PATTERN.search(body)
        if not url_match:
            continue
        method_match = _AXIOS_METHOD_PATTERN.search(body)
        method = method_match.group(1).upper() if method_match else "GET"
        call_spans.append((match.start(), match.end()))
        add_candidate(method, url_match.group("raw").strip(), match.start() + url_match.start(), "medium", "js_call")

    # Plain literal API paths anywhere in bundles (lower confidence, useful for route maps/config).
    for match in _LITERAL_PATTERN.finditer(text):
        if any(start <= match.start() < end for start, end in call_spans):
            continue
        raw = match.group("raw").strip()
        resolved, _ = _resolve_raw(raw, base_url, scope, base_hints)
        if not resolved:
            continue
        path_only, _query = _split_path_and_query(resolved)
        if not _is_usable_path(path_only, strict_literal=True):
            continue
        add_candidate("GET", raw, match.start(), "low", "js_literal")
    return observed


async def analyze_js_bundles(
    fetcher: SafeFetcher,
    base_url: str,
    scripts: list[dict[str, str]],
    scope: DiscoveryScope,
    options: DiscoveryOptions,
) -> JsAnalysisResult:
    result = JsAnalysisResult()
    seen_sources: set[str] = set()
    external_fetches = 0
    for script in scripts:
        if len(result.observed) > 4000:
            break
        url = script.get("url", "")
        inline_text = script.get("text", "")
        if inline_text:
            key = f"inline:{url}:{hash(inline_text[:200])}"
            if key in seen_sources:
                continue
            seen_sources.add(key)
            result.observed.extend(analyze_js_text(inline_text, url, base_url, scope))
            continue
        if not url or url in seen_sources or not scope.contains_url(url):
            continue
        if external_fetches >= options.max_scripts:
            result.warnings.append(f"JavaScript bundle limit ({options.max_scripts}) reached; some scripts were skipped")
            break
        seen_sources.add(url)
        external_fetches += 1
        response = await fetcher.fetch(url, max_bytes=1_450_000, accept="application/javascript,text/javascript,*/*;q=0.3")
        if response.error is not None or response.status_code != 200 or not response.content:
            continue
        result.bundles_analyzed += 1
        if response.truncated:
            result.warnings.append(f"JavaScript bundle truncated at the size limit: {urlsplit(url).path}")
        result.observed.extend(analyze_js_text(response.text, url, base_url, scope))
    return result
