from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

from apimon.core.config import Settings
from apimon.discovery.models import FetchResponse
from apimon.discovery.scope import DiscoveryScope, url_origin
from apimon.monitor.ssrf import SSRFError, validate_and_pin

USER_AGENT = "APIMon-Discovery/1.0 (+self-hosted API discovery)"


class FetchBudgetExceeded(Exception):
    pass


@dataclass
class RobotsRules:
    rules: list[tuple[bool, str]] = field(default_factory=list)  # (allow, path)

    @classmethod
    def from_text(cls, text: str) -> RobotsRules:
        rules: list[tuple[bool, str]] = []
        agents: list[str] = []
        pending_rules: list[tuple[bool, str]] = []

        def flush() -> None:
            nonlocal agents, pending_rules
            if any(agent in {"*", "apimon", "apimon-discovery"} for agent in agents):
                rules.extend(pending_rules)
            agents, pending_rules = [], []

        for raw_line in (text or "").splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            key, value = line.split(":", 1)
            key = key.strip().lower()
            value = value.strip()
            if key == "user-agent":
                if pending_rules:
                    flush()
                agents.append(value.lower())
            elif key in {"allow", "disallow"} and value:
                pending_rules.append((key == "allow", value))
            elif key == "sitemap":
                continue
        flush()
        return cls(rules=rules)

    def can_fetch(self, path: str) -> bool:
        if not path:
            path = "/"
        best_len = -1
        allowed = True
        for is_allow, prefix in self.rules:
            if path.startswith(prefix):
                if len(prefix) > best_len or (len(prefix) == best_len and is_allow):
                    best_len = len(prefix)
                    allowed = is_allow
        return allowed


class SafeFetcher:
    """Scope-limited, SSRF-pinned HTTP GET fetcher used by URL discovery."""

    def __init__(
        self,
        scope: DiscoveryScope,
        settings: Settings,
        *,
        max_requests: int = 180,
        max_bytes: int = 2_000_000,
        rate_limit_per_sec: float | None = None,
        auth_headers: dict[str, str] | None = None,
        timeout: float = 8.0,
    ) -> None:
        self.scope = scope
        self.settings = settings
        self.max_requests = max(1, max_requests)
        self.max_bytes = max(1024, max_bytes)
        self.timeout = timeout
        self.auth_headers = {str(k): str(v) for k, v in (auth_headers or {}).items()}
        limit = rate_limit_per_sec if rate_limit_per_sec is not None else (200.0 if settings.test_mode else 8.0)
        self.min_interval = 0.0 if limit <= 0 else 1.0 / limit
        self.requests_made = 0
        self.robots = RobotsRules()
        self.robots_loaded = False
        self._last_request = 0.0
        self._lock = asyncio.Lock()
        self._client: httpx.AsyncClient | None = None
        self.visited_urls: dict[str, FetchResponse] = {}

    async def __aenter__(self) -> SafeFetcher:
        self._client = httpx.AsyncClient(follow_redirects=False, timeout=httpx.Timeout(self.timeout))
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def load_robots(self, base_url: str) -> None:
        parsed = urlsplit(base_url)
        origin = url_origin(base_url)
        response = await self.fetch(f"{origin}/robots.txt", use_robots=False, max_bytes=200_000)
        if response.error is None and response.status_code == 200 and response.content:
            self.robots = RobotsRules.from_text(response.text)
        self.robots_loaded = True
        _ = parsed

    def is_allowed_by_robots(self, url: str, *, enabled: bool = True) -> bool:
        if not enabled or not self.robots_loaded:
            return True
        path = urlsplit(url).path or "/"
        return self.robots.can_fetch(path)

    async def _throttle(self) -> None:
        async with self._lock:
            if self.min_interval > 0:
                now = time.monotonic()
                wait = self.min_interval - (now - self._last_request)
                if wait > 0:
                    await asyncio.sleep(wait)
            self._last_request = time.monotonic()
            self.requests_made += 1
            if self.requests_made > self.max_requests:
                raise FetchBudgetExceeded(f"Request budget of {self.max_requests} reached")

    async def fetch(
        self,
        url: str,
        *,
        use_robots: bool = True,
        max_bytes: int | None = None,
        accept: str = "text/html,application/xhtml+xml,application/json,application/yaml,text/yaml,text/plain,application/javascript,*/*;q=0.5",
        include_auth: bool = True,
    ) -> FetchResponse:
        started = time.perf_counter()
        if not self.scope.contains_url(url):
            return FetchResponse(url, url, None, "", {}, b"", 0.0, error="out_of_scope")
        if use_robots and not self.is_allowed_by_robots(url):
            return FetchResponse(url, url, None, "", {}, b"", 0.0, error="disallowed_by_robots")
        if url in self.visited_urls:
            return self.visited_urls[url]
        try:
            await self._throttle()
        except FetchBudgetExceeded as exc:
            return FetchResponse(url, url, None, "", {}, b"", (time.perf_counter() - started) * 1000.0, error=str(exc))
        if self._client is None:
            self._client = httpx.AsyncClient(follow_redirects=False, timeout=httpx.Timeout(self.timeout))
        current = url
        requested = url
        limit = max_bytes or self.max_bytes
        hops = 0
        try:
            while True:
                if hops > 5:
                    return FetchResponse(requested, current, None, "", {}, b"", (time.perf_counter() - started) * 1000.0, error="too_many_redirects")
                pinned = await validate_and_pin(current, allowlist=self.settings.ssrf_allowlist)
                headers = {
                    "User-Agent": USER_AGENT,
                    "Accept": accept,
                    "Accept-Language": "en-US,en;q=0.8",
                    "Host": pinned.host_header,
                }
                if include_auth:
                    headers.update(self.auth_headers)
                request = self._client.build_request(
                    "GET",
                    pinned.pinned_url,
                    headers=headers,
                    extensions={"sni_hostname": pinned.sni_hostname},
                )
                response = await self._client.send(request, stream=True)
                status = response.status_code
                location = response.headers.get("location")
                if status in {301, 302, 303, 307, 308} and location:
                    next_url = urljoin(current, location)
                    await response.aclose()
                    if not self.scope.contains_url(next_url):
                        return FetchResponse(
                            requested, current, status, response.headers.get("content-type", ""), {},
                            b"", (time.perf_counter() - started) * 1000.0, error="redirected_out_of_scope",
                        )
                    current = next_url
                    hops += 1
                    continue
                chunks: list[bytes] = []
                total = 0
                truncated = False
                async for chunk in response.aiter_bytes():
                    if not chunk:
                        continue
                    if total + len(chunk) > limit:
                        chunks.append(chunk[: max(0, limit - total)])
                        total = limit
                        truncated = True
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                response_headers = {k.lower(): v[:300] for k, v in list(response.headers.items())[:40]}
                content_type = response_headers.get("content-type", "")
                await response.aclose()
                result = FetchResponse(
                    requested_url=requested,
                    final_url=current,
                    status_code=status,
                    content_type=content_type,
                    headers=response_headers,
                    content=b"".join(chunks),
                    elapsed_ms=round((time.perf_counter() - started) * 1000.0, 3),
                    truncated=truncated,
                )
                self.visited_urls[requested] = result
                return result
        except SSRFError as exc:
            return FetchResponse(requested, current, None, "", {}, b"", (time.perf_counter() - started) * 1000.0, error=f"blocked_ssrf: {exc}")
        except httpx.TimeoutException:
            return FetchResponse(requested, current, None, "", {}, b"", (time.perf_counter() - started) * 1000.0, error="timeout")
        except httpx.HTTPError as exc:
            return FetchResponse(requested, current, None, "", {}, b"", (time.perf_counter() - started) * 1000.0, error=f"http_error: {type(exc).__name__}")
        except Exception as exc:  # pragma: no cover - defensive
            return FetchResponse(requested, current, None, "", {}, b"", (time.perf_counter() - started) * 1000.0, error=f"fetch_error: {type(exc).__name__}")
