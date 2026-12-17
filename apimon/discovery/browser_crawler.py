from __future__ import annotations

import importlib.util
import json
import re
import time
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit

from apimon.core.config import Settings
from apimon.discovery.fetcher import USER_AGENT
from apimon.discovery.models import BrowserDiscoveryResult, ObservedEndpoint
from apimon.discovery.scope import DiscoveryScope, url_origin
from apimon.discovery.static_fetch import _is_page_candidate, _parse_html
from apimon.scanner.extractors_common import normalize_path

_API_PATTERN = re.compile(r"/(?:api|rest|graphql|gql|v\d+)(?:/|$)", re.IGNORECASE)
_STATIC_EXT = (".js", ".mjs", ".css", ".map", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".woff", ".woff2", ".ttf", ".mp4", ".mp3", ".pdf", ".zip")


def browser_available() -> bool:
    return importlib.util.find_spec("playwright") is not None


def _body_keys(post_data: str | None) -> list[str]:
    if not post_data:
        return []
    try:
        parsed = json.loads(post_data)
        if isinstance(parsed, dict):
            return [str(key) for key in list(parsed.keys())[:25]]
    except Exception:
        return []
    return []


async def discover_with_browser(
    start_url: str,
    scope: DiscoveryScope,
    settings: Settings,
    *,
    auth_headers: dict[str, str] | None = None,
    max_pages: int = 5,
    max_duration_s: float = 40.0,
    navigation_timeout_ms: int = 15000,
) -> BrowserDiscoveryResult:
    result = BrowserDiscoveryResult()
    if not browser_available():
        result.warnings.append("Deep browser scan unavailable: install the webscan extra (pip install 'apimon[webscan]' && playwright install chromium)")
        return result
    from apimon.monitor.ssrf import SSRFError, validate_and_pin

    try:
        await validate_and_pin(start_url, allowlist=settings.ssrf_allowlist)
    except SSRFError as exc:
        result.warnings.append(f"Browser deep scan skipped: {exc}")
        return result
    from playwright.async_api import async_playwright  # type: ignore

    started = time.monotonic()
    auth = {str(k).lower(): str(v) for k, v in (auth_headers or {}).items()}
    playwright = None
    browser = None
    context = None
    blocked_requests = 0
    validated_origins: set[str] = set()
    captured: list[dict[str, Any]] = []
    page_anchors: list[str] = []

    def on_response(response: Any) -> None:
        try:
            request = response.request
            url = response.url
            if not scope.contains_url(url):
                return
            resource_type = str(getattr(request, "resource_type", "") or "").lower()
            path = urlsplit(url).path or "/"
            lower = path.lower()
            if lower.endswith(_STATIC_EXT):
                return
            headers = response.headers or {}
            content_type = str(headers.get("content-type", ""))
            status = int(response.status)
            is_api = resource_type in {"xhr", "fetch"} or "json" in content_type.lower() or bool(_API_PATTERN.search(path)) or lower.endswith(("/graphql", "/gql"))
            if not is_api:
                return
            post_data = None
            try:
                post_data = request.post_data
            except Exception:
                post_data = None
            captured.append(
                {
                    "method": str(request.method or "GET").upper(),
                    "path": path,
                    "url": url,
                    "status": status,
                    "content_type": content_type,
                    "resource_type": resource_type,
                    "body_keys": _body_keys(post_data),
                }
            )
        except Exception:
            return

    try:
        playwright = await async_playwright().start()
        browser = await playwright.chromium.launch(
            headless=True,
            chromium_sandbox=False,
            args=["--disable-dev-shm-usage", "--disable-gpu", "--no-first-run", "--no-default-browser-check"],
        )
        context = await browser.new_context(
            accept_downloads=False,
            java_script_enabled=True,
            ignore_https_errors=False,
            service_workers="block",
            viewport={"width": 1280, "height": 900},
            user_agent=USER_AGENT,
        )

        async def route_handler(route: Any) -> None:
            nonlocal blocked_requests
            try:
                url = route.request.url
                if not url.startswith(("http://", "https://")) or not scope.contains_url(url):
                    blocked_requests += 1
                    await route.abort()
                    return
                origin = url_origin(url)
                if origin and origin not in validated_origins:
                    try:
                        await validate_and_pin(url, allowlist=settings.ssrf_allowlist)
                    except SSRFError:
                        blocked_requests += 1
                        await route.abort()
                        return
                    validated_origins.add(origin)
                headers = dict(route.request.headers)
                headers.update(auth)
                await route.continue_(headers=headers)
            except Exception:
                try:
                    await route.abort()
                except Exception:
                    pass

        await context.route("**/*", route_handler)

        async def visit(page_url: str) -> Any:
            page = await context.new_page()  # type: ignore[union-attr]
            page.on("response", on_response)
            try:
                await page.goto(page_url, wait_until="domcontentloaded", timeout=navigation_timeout_ms)
                try:
                    await page.wait_for_load_state("networkidle", timeout=4500)
                except Exception:
                    pass
                await page.wait_for_timeout(600)
                try:
                    page_anchors.extend(await page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)"))
                except Exception:
                    pass
                try:
                    html = await page.content()
                    parser = _parse_html(html)
                    # Catch links rendered by client-side frameworks without relying on DOM eval.
                    page_anchors.extend(urljoin(page_url, link.get("href", "")) for link in parser.links if link.get("href"))
                except Exception:
                    pass
                result.pages_visited.append(page.url or page_url)
            finally:
                try:
                    await page.close()
                except Exception:
                    pass

        await visit(start_url)
        anchor_candidates: list[str] = []
        seen_anchor: set[str] = set()
        origin = url_origin(start_url)
        for raw_anchor in page_anchors:
            if not raw_anchor:
                continue
            absolute = raw_anchor.split("#", 1)[0]
            if absolute in seen_anchor or absolute in result.pages_visited:
                continue
            if not absolute.startswith(("http://", "https://")) or not scope.contains_url(absolute):
                continue
            if url_origin(absolute) != origin and not scope.allow_subdomains:
                continue
            path = urlsplit(absolute).path or "/"
            if _API_PATTERN.search(path) or path.lower().endswith(".json"):
                continue
            if not _is_page_candidate(absolute, scope, origin):
                continue
            seen_anchor.add(absolute)
            anchor_candidates.append(absolute)
        for page_url in anchor_candidates[: max(0, max_pages - 1)]:
            if time.monotonic() - started > max_duration_s:
                result.warnings.append("Browser deep scan time budget reached; some pages were not visited")
                break
            try:
                await visit(page_url)
            except Exception:
                result.warnings.append(f"Could not render page: {urlsplit(page_url).path}")
    except Exception as exc:
        result.warnings.append(f"Browser deep scan could not run: {type(exc).__name__}")
        return result
    finally:
        for closable in (context, browser):
            if closable is not None:
                try:
                    await closable.close()
                except Exception:
                    pass
        if playwright is not None:
            try:
                await playwright.stop()
            except Exception:
                pass

    if browser is None or not result.pages_visited:
        return result
    result.used = True
    if blocked_requests:
        result.warnings.append(f"Blocked {blocked_requests} out-of-scope browser request(s)")
    seen: set[tuple[str, str]] = set()
    for entry in captured:
        path = normalize_path(entry["path"])
        method = entry["method"]
        if path.lower().endswith(_STATIC_EXT) or path in {"", "/favicon.ico"}:
            continue
        if not (_API_PATTERN.search(path) or entry["resource_type"] in {"xhr", "fetch"} or "json" in entry["content_type"].lower() or path.lower().endswith(("/graphql", "/gql"))):
            continue
        concrete = path
        key = (method, concrete)
        if key in seen:
            continue
        seen.add(key)
        parsed = urlsplit(entry["url"])
        query_keys = [name for name, _ in parse_qsl(parsed.query, keep_blank_values=True)]
        parameters = [{"name": name, "in": "query", "required": False} for name in query_keys]
        parameters.extend({"name": name, "in": "body", "required": False} for name in entry["body_keys"])
        status = int(entry["status"])
        result.observed.append(
            ObservedEndpoint(
                method=method,
                path=concrete,
                source_type="browser",
                source_url=entry["url"],
                snippet=f"{method} {concrete} → HTTP {status} {entry['content_type'].split(';')[0]}",
                description="Observed in browser network traffic",
                auth_required=True if status in {401, 403} else None,
                parameters=parameters,
                query_keys=query_keys,
                body_keys=list(entry["body_keys"]),
                status_code=status,
                content_type=entry["content_type"],
                framework="browser",
                tags=["browser", entry["resource_type"] or "xhr"],
                concrete_path=concrete,
                observed_status=status,
            )
        )
    return result
