from __future__ import annotations

import json
import ssl
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from uuid import uuid4

import httpx

from apimon.core.logging import redact_mapping
from apimon.monitor.ssrf import SSRFError, validate_and_pin

SENSITIVE_REQUEST_HEADERS = {"authorization", "cookie", "proxy-authorization", "x-api-key"}
REDIRECT_STATUSES = {301, 302, 303, 307, 308}
MAX_REDIRECTS = 5
MAX_ASSERTION_BODY_CHARS = 1_000_000


@dataclass
class CheckTarget:
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    query_params: dict[str, Any] = field(default_factory=dict)
    body: str | None = None
    timeout_s: float = 10.0
    expected_status: list[int] = field(default_factory=lambda: [200])
    assertions: list[dict[str, Any]] = field(default_factory=list)
    max_latency_ms: int | None = None
    follow_redirects: bool = False
    region_label: str = "default"


@dataclass
class CheckOutcome:
    total_ms: float
    dns_ms: float | None
    connect_ms: float | None
    tls_ms: float | None
    ttfb_ms: float | None
    transfer_ms: float | None
    status_code: int | None
    response_size: int | None
    error_type: str | None
    error_message: str | None
    assertion_failures: list[str]
    response_headers: dict[str, str]
    body_snippet: str | None
    ssl_expires_at: datetime | None = None
    success: bool = False
    latency_exceeded: bool = False
    redirect_chain: list[str] = field(default_factory=list)


class TraceRecorder:
    """Async httpcore trace callback used to derive phase timings for httpx requests."""

    def __init__(self) -> None:
        self.events: list[tuple[str, float]] = []

    async def __call__(self, name: str, info: dict[str, Any]) -> None:
        self.events.append((name, time.perf_counter()))

    def _first(self, name: str) -> float | None:
        for event_name, timestamp in self.events:
            if event_name == name:
                return timestamp
        return None

    def _last(self, name: str) -> float | None:
        for event_name, timestamp in reversed(self.events):
            if event_name == name:
                return timestamp
        return None

    def _span(self, start: str, end: str) -> float | None:
        a, b = self._first(start), self._last(end)
        if a is None or b is None or b < a:
            return None
        return (b - a) * 1000.0

    def timings(self) -> dict[str, float | None]:
        connect = self._span("connection.connect_tcp.started", "connection.connect_tcp.complete")
        if connect is None:
            connect = self._span("connection.connect_unix_socket.started", "connection.connect_unix_socket.complete")
        tls = self._span("connection.start_tls.started", "connection.start_tls.complete")
        send_start = self._first("http11.send_request_headers.started")
        headers_complete = self._last("http11.receive_response_headers.complete")
        ttfb = (headers_complete - send_start) * 1000.0 if send_start is not None and headers_complete is not None and headers_complete >= send_start else None
        body_complete = self._last("http11.receive_response_body.complete")
        if body_complete is None:
            body_complete = self._last("http11.response_closed.complete")
        transfer = (body_complete - headers_complete) * 1000.0 if headers_complete is not None and body_complete is not None and body_complete >= headers_complete else None
        return {"connect_ms": connect, "tls_ms": tls, "ttfb_ms": ttfb, "transfer_ms": transfer}


def render_template(template: str | None) -> str | None:
    if not template:
        return template
    now = datetime.now(UTC)
    return (
        template.replace("{{timestamp}}", str(int(now.timestamp())))
        .replace("{{iso_date}}", now.isoformat())
        .replace("{{uuid}}", str(uuid4()))
    )


def merge_query_params(url: str, params: dict[str, Any] | None) -> str:
    if not params:
        return url
    parsed = urlsplit(url)
    existing = parse_qsl(parsed.query, keep_blank_values=True)
    keys = {key for key, _ in existing}
    for key, value in params.items():
        if value is None:
            continue
        if key in keys:
            existing = [(k, v) for k, v in existing if k != key]
        if isinstance(value, (list, tuple)):
            for item in value:
                existing.append((key, str(item)))
        else:
            existing.append((key, str(value)))
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", urlencode(existing), ""))


def json_path_get(payload: Any, path: str) -> tuple[bool, Any]:
    current = payload
    if not path:
        return True, current
    for part in path.split("."):
        if isinstance(current, dict):
            if part not in current:
                return False, None
            current = current[part]
        elif isinstance(current, list):
            try:
                index = int(part)
            except ValueError:
                return False, None
            if index < 0 or index >= len(current):
                return False, None
            current = current[index]
        else:
            return False, None
    return True, current


def evaluate_assertions(assertions: list[dict[str, Any]], body_text: str) -> list[str]:
    failures: list[str] = []
    for assertion in assertions:
        if not isinstance(assertion, dict):
            failures.append("Assertion must be an object")
            continue
        kind = assertion.get("type")
        if kind == "contains":
            needle = str(assertion.get("value", ""))
            if needle not in body_text:
                failures.append(f"Body does not contain {needle!r}")
        elif kind == "json_path_equals":
            path = str(assertion.get("path", ""))
            expected = assertion.get("value")
            try:
                payload = json.loads(body_text[:MAX_ASSERTION_BODY_CHARS])
            except Exception:
                failures.append(f"Response is not valid JSON for path {path!r}")
                continue
            found, actual = json_path_get(payload, path)
            if not found:
                failures.append(f"JSON path {path!r} was not found")
            elif actual != expected:
                failures.append(f"JSON path {path!r} expected {expected!r} but got {actual!r}")
        else:
            failures.append(f"Unsupported assertion type: {kind!r}")
    return failures


def sanitize_response_headers(response: httpx.Response) -> dict[str, str]:
    raw = {key.lower(): value for key, value in response.headers.items()}
    redacted = redact_mapping(raw)
    sanitized: dict[str, str] = {}
    for key, value in list(redacted.items())[:40]:
        sanitized[str(key)] = str(value)[:300]
    return sanitized


def _extract_ssl_expiry(response: httpx.Response) -> datetime | None:
    try:
        network_stream = response.extensions.get("network_stream")
        if network_stream is None:
            return None
        ssl_object = network_stream.get_extra_info("ssl_object")
        if ssl_object is None:
            return None
        certificate = ssl_object.getpeercert()
        not_after = certificate.get("notAfter") if isinstance(certificate, dict) else None
        if not not_after:
            return None
        timestamp = ssl.cert_time_to_seconds(not_after)
        return datetime.fromtimestamp(timestamp, tz=UTC)
    except Exception:
        return None


def _classify_connect_error(exc: Exception) -> tuple[str, str]:
    message = str(exc)
    lower = message.lower()
    if "ssl" in lower or "certificate" in lower or "tls" in lower:
        return "tls_error", "TLS handshake or certificate verification failed"
    if "refused" in lower or "10061" in lower or "connection refused" in lower:
        return "connection_refused", "Connection refused by target host"
    if "name or service" in lower or "getaddrinfo" in lower or "nodename" in lower or "no address" in lower:
        return "dns_failure", "DNS resolution failed for target host"
    return "connection_error", "Could not connect to target host"


def _clean_message(message: str, limit: int = 500) -> str:
    return " ".join(message.split())[:limit]


async def run_check(
    target: CheckTarget,
    *,
    allowlist: list[str] | tuple[str, ...] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> CheckOutcome:
    started = time.perf_counter()
    method = target.method.upper()
    headers = {str(k): str(v) for k, v in (target.headers or {}).items()}
    body_text_input = render_template(target.body)
    body_bytes = body_text_input.encode("utf-8") if body_text_input and method not in {"GET", "HEAD"} else None
    current_url = merge_query_params(target.url, target.query_params)
    redirect_chain: list[str] = []
    totals: dict[str, float | None] = {"dns_ms": 0.0, "connect_ms": 0.0, "tls_ms": 0.0, "ttfb_ms": 0.0, "transfer_ms": 0.0}

    def _accumulate(name: str, value: float | None) -> None:
        if value is None:
            return
        current = totals[name]
        totals[name] = (current or 0.0) + value

    final_response: httpx.Response | None = None
    body_text = ""
    error_type: str | None = None
    error_message: str | None = None
    ssl_expires_at: datetime | None = None
    redirects = 0
    response_headers: dict[str, str] = {}

    try:
        async with httpx.AsyncClient(transport=transport, follow_redirects=False, timeout=httpx.Timeout(target.timeout_s)) as client:
            while True:
                pinned = await validate_and_pin(current_url, allowlist=allowlist)
                _accumulate("dns_ms", pinned.dns_ms)
                recorder = TraceRecorder()
                request_headers = dict(headers)
                request_headers["Host"] = pinned.host_header
                if body_bytes is not None and not any(k.lower() == "content-type" for k in request_headers):
                    request_headers["Content-Type"] = "application/json"
                request = client.build_request(
                    method,
                    pinned.pinned_url,
                    headers=request_headers,
                    content=body_bytes,
                    extensions={"sni_hostname": pinned.sni_hostname, "trace": recorder},
                )
                response = await client.send(request, stream=True)
                content = await response.aread()
                if final_response is None:
                    ssl_expires_at = _extract_ssl_expiry(response)
                await response.aclose()
                timings = recorder.timings()
                for key, value in timings.items():
                    _accumulate(key, value)

                if target.follow_redirects and response.status_code in REDIRECT_STATUSES and response.headers.get("location"):
                    redirects += 1
                    if redirects > MAX_REDIRECTS:
                        error_type = "invalid_response"
                        error_message = "Too many redirects"
                        break
                    location = response.headers["location"]
                    next_url = urljoin(current_url, location)
                    redirect_chain.append(next_url)
                    old_host = urlsplit(current_url).hostname
                    new_host = urlsplit(next_url).hostname
                    if old_host != new_host:
                        headers = {k: v for k, v in headers.items() if k.lower() not in SENSITIVE_REQUEST_HEADERS}
                    if (response.status_code == 303 and method != "HEAD") or (response.status_code in {301, 302} and method == "POST"):
                        method = "GET"
                        body_bytes = None
                        headers = {k: v for k, v in headers.items() if k.lower() not in {"content-type", "content-length"}}
                    current_url = next_url
                    continue

                final_response = response
                body_text = content[:MAX_ASSERTION_BODY_CHARS].decode("utf-8", errors="ignore")
                response_headers = sanitize_response_headers(response)
                break
    except SSRFError as exc:
        error_type = "blocked_ssrf"
        error_message = str(exc)
    except httpx.TimeoutException:
        error_type = "timeout"
        error_message = f"Request timed out after {target.timeout_s:g}s"
    except httpx.ConnectError as exc:
        error_type, error_message = _classify_connect_error(exc)
        if error_type == "connection_error":
            error_message = _clean_message(str(exc)) or error_message
    except httpx.RemoteProtocolError as exc:
        error_type = "invalid_response"
        error_message = _clean_message(str(exc)) or "Invalid HTTP response"
    except httpx.DecodingError:
        error_type = "invalid_response"
        error_message = "Response could not be decoded"
    except httpx.HTTPError as exc:
        error_type = "network_error"
        error_message = _clean_message(str(exc)) or "Network request failed"
    except Exception as exc:  # pragma: no cover - defensive
        error_type = "network_error"
        error_message = _clean_message(str(exc)) or "Network request failed"

    assertion_failures: list[str] = []
    if error_type is None and final_response is not None:
        expected = target.expected_status or [200]
        if final_response.status_code not in expected:
            error_type = "unexpected_status"
            error_message = f"Expected status {expected}, got {final_response.status_code}"
        else:
            assertion_failures = evaluate_assertions(target.assertions or [], body_text)
            if assertion_failures:
                error_type = "assertion_failed"
                error_message = assertion_failures[0]

    total_ms = round((time.perf_counter() - started) * 1000.0, 3)
    latency_exceeded = bool(target.max_latency_ms is not None and total_ms > target.max_latency_ms)
    success = error_type is None and not assertion_failures and final_response is not None
    snippet = None
    if (error_type is not None or assertion_failures) and final_response is not None:
        snippet = body_text[:2000]
    rounded_timings = {key: (round(value, 3) if value is not None else None) for key, value in totals.items()}
    return CheckOutcome(
        total_ms=total_ms,
        dns_ms=rounded_timings["dns_ms"],
        connect_ms=rounded_timings["connect_ms"],
        tls_ms=rounded_timings["tls_ms"],
        ttfb_ms=rounded_timings["ttfb_ms"],
        transfer_ms=rounded_timings["transfer_ms"],
        status_code=final_response.status_code if final_response is not None else None,
        response_size=len(final_response.content) if final_response is not None else None,
        error_type=error_type,
        error_message=error_message,
        assertion_failures=assertion_failures,
        response_headers=response_headers,
        body_snippet=snippet,
        ssl_expires_at=ssl_expires_at,
        success=success,
        latency_exceeded=latency_exceeded,
        redirect_chain=redirect_chain,
    )
