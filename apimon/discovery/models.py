from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from apimon.core.errors import AppError


class DiscoveryError(AppError):
    def __init__(self, message: str, *, code: str = "discovery_failed", status_code: int = 400, details: Any = None) -> None:
        super().__init__(code, message, status_code=status_code, details=details)


ProgressCallback = Callable[[str, int, str], Awaitable[None] | None]


@dataclass
class FetchResponse:
    requested_url: str
    final_url: str
    status_code: int | None
    content_type: str
    headers: dict[str, str]
    content: bytes
    elapsed_ms: float
    error: str | None = None
    truncated: bool = False

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="ignore")

    @property
    def ok(self) -> bool:
        return self.error is None and self.status_code is not None and 200 <= self.status_code < 400

    @property
    def is_json(self) -> bool:
        return "json" in (self.content_type or "").lower()

    @property
    def is_html(self) -> bool:
        return "html" in (self.content_type or "").lower()


@dataclass
class ObservedEndpoint:
    method: str
    path: str
    source_type: str
    source_url: str
    snippet: str = ""
    line: int | None = None
    description: str | None = None
    name: str | None = None
    auth_required: bool | None = None
    parameters: list[dict[str, Any]] = field(default_factory=list)
    query_keys: list[str] = field(default_factory=list)
    body_keys: list[str] = field(default_factory=list)
    status_code: int | None = None
    content_type: str | None = None
    latency_ms: float | None = None
    framework: str | None = None
    tags: list[str] = field(default_factory=list)
    concrete_path: str | None = None
    observed_template: bool = False
    observed_status: int | None = None


@dataclass
class ClusteredEndpoint:
    method: str
    path: str
    name: str | None = None
    description: str | None = None
    auth_required: bool | None = None
    confidence: str = "medium"
    source_origin: str = "url_discovery"
    tags: list[str] = field(default_factory=list)
    parameters: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    baseline: dict[str, Any] | None = None
    framework: str | None = None


@dataclass
class DiscoveryOutcome:
    start_url: str
    base_url: str
    candidates: list[ClusteredEndpoint] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    mode_used: str = "static"


@dataclass
class StaticDiscoveryResult:
    observed: list[ObservedEndpoint] = field(default_factory=list)
    pages: list[str] = field(default_factory=list)
    scripts: list[dict[str, str]] = field(default_factory=list)  # {url, text}
    warnings: list[str] = field(default_factory=list)
    specs_found: list[str] = field(default_factory=list)
    pages_fetched: int = 0
    specs_probed: int = 0
    sitemap_urls: list[str] = field(default_factory=list)


@dataclass
class BrowserDiscoveryResult:
    observed: list[ObservedEndpoint] = field(default_factory=list)
    pages_visited: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    used: bool = False


@dataclass
class DiscoveryOptions:
    mode: str = "auto"
    probe: bool = True
    max_pages: int = 10
    max_scripts: int = 25
    max_probes: int = 35
    max_requests: int = 180
    max_browser_pages: int = 5
    respect_robots: bool = True
