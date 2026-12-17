from __future__ import annotations

import re
from collections import deque
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit

from apimon.discovery.fetcher import SafeFetcher
from apimon.discovery.models import DiscoveryOptions, ObservedEndpoint, StaticDiscoveryResult
from apimon.discovery.scope import DiscoveryScope, url_origin
from apimon.scanner.models import SourceFile
from apimon.scanner.specs import parse_openapi

SPEC_PATHS = [
    "/openapi.json",
    "/openapi.yaml",
    "/openapi.yml",
    "/swagger.json",
    "/swagger.yaml",
    "/api-docs",
    "/api-docs.json",
    "/v3/api-docs",
    "/swagger/v1/swagger.json",
    "/api/openapi.json",
    "/spec/openapi.json",
    "/docs/openapi.json",
    "/.well-known/openapi.json",
    "/.well-known/openapi.yaml",
]
NON_HTML_EXTENSIONS = {
    ".js", ".mjs", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".woff", ".woff2",
    ".ttf", ".pdf", ".zip", ".gz", ".map", ".mp4", ".mp3", ".xml", ".txt", ".json", ".webmanifest",
}
SKIP_LINK_PATTERN = re.compile(r"(?:^|/)(?:logout|signout|sign-out|delete|remove|unsubscribe)(?:/|$|\?)", re.IGNORECASE)
API_LINK_PATTERN = re.compile(r"/(?:api|graphql|rest|v\d+)(?:/|$)", re.IGNORECASE)


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[dict[str, str]] = []
        self.scripts: list[dict[str, str]] = []
        self.forms: list[dict[str, Any]] = []
        self._in_script = False
        self._script_buffer: list[str] = []
        self._current_form: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key.lower(): (value or "") for key, value in attrs}
        if tag == "a" and attributes.get("href"):
            self.links.append({"href": attributes["href"], "type": attributes.get("type", "")})
        elif tag == "script":
            if attributes.get("src"):
                self.scripts.append({"src": attributes["src"], "inline": ""})
            else:
                self._in_script = True
                self._script_buffer = []
        elif tag == "link":
            href = attributes.get("href", "")
            rel = attributes.get("rel", "").lower()
            if href and any(token in rel.split() for token in ("modulepreload", "preload")) and ("script" in attributes.get("as", "").lower() or href.endswith((".js", ".mjs"))):
                self.scripts.append({"src": href, "inline": ""})
            elif href and "manifest" in rel.split():
                self.scripts.append({"manifest": href})
        elif tag == "form":
            self._current_form = {"action": attributes.get("action", ""), "method": (attributes.get("method") or "GET").upper(), "fields": []}
        elif tag in {"input", "select", "textarea"} and self._current_form is not None:
            name = attributes.get("name", "").strip()
            field_type = attributes.get("type", "text").lower()
            if name and field_type not in {"submit", "button", "reset", "image"} and name not in self._current_form["fields"]:
                self._current_form["fields"].append(name)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._in_script:
            self._in_script = False
            text = "".join(self._script_buffer).strip()
            if text:
                self.scripts.append({"inline": text})
            self._script_buffer = []
        elif tag == "form" and self._current_form is not None:
            self.forms.append(self._current_form)
            self._current_form = None

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._script_buffer.append(data)


def _parse_html(text: str) -> _PageParser:
    parser = _PageParser()
    try:
        parser.feed(text)
    except Exception:
        pass
    return parser


def _clean_path(url: str) -> str:
    return urlsplit(url).path or "/"


def _is_page_candidate(url: str, scope: DiscoveryScope, start_origin: str) -> bool:
    if not scope.contains_url(url):
        return False
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        return False
    path = parsed.path or "/"
    lower = path.lower()
    if SKIP_LINK_PATTERN.search(path):
        return False
    if lower.endswith(tuple(NON_HTML_EXTENSIONS)) or "." in lower.rsplit("/", 1)[-1] and not lower.endswith(".html"):
        return False
    return True


def _api_link_candidate(href: str, link_type: str) -> bool:
    if link_type.lower().startswith("application/json"):
        return True
    return bool(API_LINK_PATTERN.search(href))


async def discover_static(
    fetcher: SafeFetcher,
    start_url: str,
    scope: DiscoveryScope,
    options: DiscoveryOptions,
) -> StaticDiscoveryResult:
    result = StaticDiscoveryResult()
    origin = url_origin(start_url)
    start_path = urlsplit(start_url).path or "/"
    await fetcher.load_robots(origin)
    homepage = await fetcher.fetch(start_url, use_robots=False)
    scripts_seen: set[str] = set()
    pages_seen: set[str] = set()
    queue: deque[str] = deque()

    def add_scripts(parser: _PageParser, page_url: str) -> None:
        for script in parser.scripts:
            if "manifest" in script:
                continue
            if script.get("src"):
                absolute = urljoin(page_url, script["src"])
                if not scope.contains_url(absolute):
                    continue
                if absolute.lower().endswith((".js", ".mjs")) or "javascript" in script["src"].lower() or absolute not in scripts_seen:
                    if absolute not in scripts_seen:
                        scripts_seen.add(absolute)
                        result.scripts.append({"url": absolute, "text": ""})
            elif script.get("inline"):
                result.scripts.append({"url": page_url, "text": script["inline"]})

    def process_page(url: str, response) -> None:  # type: ignore[no-untyped-def]
        text = response.text
        parser = _parse_html(text)
        add_scripts(parser, url)
        base_href = url
        for link in parser.links:
            href = (link.get("href") or "").strip()
            if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
                continue
            absolute = urljoin(base_href, href)
            if not scope.contains_url(absolute):
                continue
            path = _clean_path(absolute)
            if _api_link_candidate(path, link.get("type", "")) or ("/api/" in absolute and "?" in absolute):
                parsed = urlsplit(absolute)
                if parsed.path and parsed.path != "/":
                    result.observed.append(
                        ObservedEndpoint(
                            method="GET",
                            path=parsed.path,
                            source_type="link",
                            source_url=url,
                            snippet=href[:240],
                            description=None,
                            query_keys=[key for key, _ in parse_qsl(parsed.query, keep_blank_values=True)],
                            concrete_path=parsed.path,
                            tags=["link"],
                        )
                    )
                continue
            if len(pages_seen) + len(queue) < options.max_pages + 2 and _is_page_candidate(absolute, scope, origin):
                cleaned = absolute.split("#", 1)[0]
                if cleaned not in pages_seen and cleaned not in queue:
                    queue.append(cleaned)
        for form in parser.forms:
            action = str(form.get("action") or "").strip()
            target = urljoin(url, action) if action else url
            if not scope.contains_url(target):
                continue
            parsed = urlsplit(target)
            method = str(form.get("method") or "GET").upper()
            if method not in {"GET", "POST"}:
                method = "GET"
            fields = [str(name) for name in form.get("fields", [])]
            result.observed.append(
                ObservedEndpoint(
                    method=method,
                    path=parsed.path or "/",
                    source_type="form",
                    source_url=url,
                    snippet=f"<form action={action or url} method={method}> fields: {', '.join(fields[:10])}",
                    description="HTML form submission" if method == "POST" else "HTML GET form",
                    parameters=[{"name": name, "in": "body" if method == "POST" else "query", "required": False} for name in fields],
                    query_keys=fields if method == "GET" else [],
                    body_keys=fields if method == "POST" else [],
                    tags=["form"],
                    concrete_path=parsed.path or "/",
                )
            )

    # Homepage
    if homepage.error:
        result.warnings.append(f"Homepage could not be fetched: {homepage.error}")
    elif homepage.status_code and homepage.status_code >= 400:
        result.warnings.append(f"Homepage returned HTTP {homepage.status_code}")
    if homepage.error is None and homepage.content:
        result.pages.append(homepage.final_url)
        pages_seen.add(homepage.final_url)
        pages_seen.add(start_url)
        result.pages_fetched += 1
        process_page(homepage.final_url, homepage)

    # Sitemap
    for sitemap_path in ("/sitemap.xml", "/sitemap_index.xml"):
        sitemap_url = origin + sitemap_path
        if not fetcher.is_allowed_by_robots(sitemap_url):
            continue
        sitemap = await fetcher.fetch(sitemap_url, use_robots=False, max_bytes=500_000, accept="application/xml,text/xml,*/*;q=0.3")
        if sitemap.error is None and sitemap.status_code == 200 and sitemap.content:
            for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sitemap.text, flags=re.IGNORECASE):
                loc = loc.strip()
                if _is_page_candidate(loc, scope, origin):
                    cleaned = loc.split("#", 1)[0]
                    if cleaned not in pages_seen and cleaned not in queue:
                        result.sitemap_urls.append(cleaned)
                        queue.append(cleaned)
            break

    # Crawl a bounded set of same-scope HTML pages
    while queue and len(pages_seen) < options.max_pages:
        page_url = queue.popleft()
        if page_url in pages_seen:
            continue
        if not fetcher.is_allowed_by_robots(page_url):
            continue
        pages_seen.add(page_url)
        response = await fetcher.fetch(page_url, use_robots=True)
        if response.error is not None or not response.content:
            continue
        result.pages_fetched += 1
        if response.is_html or "html" in response.text[:300].lower():
            result.pages.append(response.final_url)
            process_page(response.final_url, response)

    # Common OpenAPI / Swagger spec locations (highest confidence source)
    probe_paths = list(SPEC_PATHS)
    if start_path not in {"", "/"} and not start_path.endswith((".html", ".htm")):
        prefix = start_path.rstrip("/")
        for spec_path in SPEC_PATHS[:5]:
            extended = prefix + spec_path
            if extended not in probe_paths:
                probe_paths.append(extended)
    for spec_path in probe_paths:
        spec_url = origin + spec_path
        if spec_url in fetcher.visited_urls:
            continue
        if not fetcher.is_allowed_by_robots(spec_url):
            continue
        result.specs_probed += 1
        response = await fetcher.fetch(
            spec_url,
            use_robots=True,
            max_bytes=1_500_000,
            accept="application/json,application/yaml,text/yaml,text/plain,*/*;q=0.2",
        )
        if response.error is not None or response.status_code != 200 or not response.content:
            continue
        content_type = response.content_type.lower()
        if not any(token in content_type for token in ("json", "yaml", "yml", "text/plain", "octet-stream")) and not response.text.lstrip().startswith(("{", "openapi:", "swagger:")):
            continue
        source_file = SourceFile(rel_path=spec_url, abs_path=spec_url, size=len(response.content), text=response.text)
        candidates, _hint, _service = parse_openapi(source_file)
        if not candidates:
            continue
        if spec_url not in result.specs_found:
            result.specs_found.append(spec_url)
        for candidate in candidates:
            result.observed.append(
                ObservedEndpoint(
                    method=candidate.method,
                    path=candidate.path,
                    source_type="openapi",
                    source_url=spec_url,
                    snippet=f"OpenAPI operation from {urlsplit(spec_url).path}",
                    description=candidate.description,
                    auth_required=candidate.auth_required,
                    parameters=candidate.parameters,
                    framework="openapi",
                    tags=list(candidate.tags),
                    concrete_path=None,
                    observed_template=True,
                )
            )
    return result
