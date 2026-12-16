from __future__ import annotations

import gzip
import json
import queue
import random
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from .redaction import redact_body, redact_headers
from .route import normalize_route_pattern

__version__ = "1.0.0"
DEFAULT_ENDPOINT = "http://127.0.0.1:8000/ingest/v1/batch"


def _normalize_endpoint(endpoint: str) -> str:
    value = (endpoint or DEFAULT_ENDPOINT).strip().rstrip("/")
    if "/ingest/v1/batch" in value:
        return value
    return value + "/ingest/v1/batch"


def _iso_timestamp(value: Any) -> str:
    if value is None:
        return datetime.now(UTC).isoformat()
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC).isoformat()
        return value.astimezone(UTC).isoformat()
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=UTC).isoformat()
    return str(value)


class APIMonClient:
    """Bounded, batched, non-blocking real-traffic reporter.

    Every public method swallows all exceptions so monitoring can never crash or
    slow down the host application. If APIMon is unreachable, batches are dropped
    silently after the in-memory queue limit or bounded retries.
    """

    def __init__(
        self,
        api_key: str,
        *,
        endpoint: str = DEFAULT_ENDPOINT,
        app_name: str = "python-app",
        language: str = "python",
        framework: str | None = None,
        sampling_rate: float = 1.0,
        ignore_paths: Iterable[str] = (),
        capture_headers: bool = False,
        capture_body: bool = False,
        max_queue_size: int = 1000,
        batch_size: int = 100,
        flush_interval: float = 2.0,
        timeout: float = 3.0,
        max_retries: int = 2,
    ) -> None:
        if not api_key or not str(api_key).strip():
            raise ValueError("APIMonClient requires a project API key")
        self.api_key = str(api_key).strip()
        self.endpoint = _normalize_endpoint(endpoint)
        self.app_name = app_name
        self.language = language
        self.framework = framework
        self.sampling_rate = max(0.0, min(1.0, float(sampling_rate)))
        self.ignore_paths = tuple(str(path).rstrip("*") for path in ignore_paths if str(path).strip())
        self.capture_headers = bool(capture_headers)
        self.capture_body = bool(capture_body)
        self.batch_size = max(1, int(batch_size))
        self.flush_interval = max(0.05, float(flush_interval))
        self.timeout = max(0.2, float(timeout))
        self.max_retries = max(0, int(max_retries))
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=max(1, int(max_queue_size)))
        self._stop = threading.Event()
        self._dropped = 0
        self._pending = 0
        self._pending_condition = threading.Condition()
        self._lock = threading.Lock()
        self._rng = random.Random()
        self._thread = threading.Thread(target=self._run, name="apimon-sdk-reporter", daemon=True)
        self._thread.start()

    @property
    def dropped_count(self) -> int:
        with self._lock:
            return self._dropped

    def _should_ignore(self, path: str) -> bool:
        clean = path.split("?", 1)[0]
        for prefix in self.ignore_paths:
            if prefix and (clean == prefix or clean.startswith(prefix.rstrip("/") + "/") or clean.startswith(prefix)):
                return True
        return False

    def record(
        self,
        *,
        method: str,
        route: str,
        status_code: int,
        duration_ms: float,
        request_size: int = 0,
        response_size: int = 0,
        error_class: str | None = None,
        error_message: str | None = None,
        trace_id: str | None = None,
        timestamp: Any = None,
        headers: dict[str, Any] | None = None,
        body: Any = None,
    ) -> None:
        try:
            raw_path = str(route or "/")
            if self._should_ignore(raw_path):
                return
            if self.sampling_rate <= 0.0 or (self.sampling_rate < 1.0 and self._rng.random() > self.sampling_rate):
                return
            entry: dict[str, Any] = {
                "timestamp": _iso_timestamp(timestamp),
                "method": str(method or "GET").upper()[:10],
                "route": normalize_route_pattern(raw_path),
                "status_code": int(status_code),
                "duration_ms": round(max(0.0, float(duration_ms)), 3),
                "request_size": max(0, int(request_size or 0)),
                "response_size": max(0, int(response_size or 0)),
                "error_class": (str(error_class)[:120] if error_class else None),
                "error_message": (str(error_message)[:400] if error_message else None),
                "trace_id": (str(trace_id)[:80] if trace_id else None),
            }
            if self.capture_headers and headers:
                entry["captured_headers"] = redact_headers(headers)
            if self.capture_body and body is not None:
                entry["captured_body"] = redact_body(body)
            try:
                self._queue.put_nowait(entry)
                with self._pending_condition:
                    self._pending += 1
            except queue.Full:
                with self._lock:
                    self._dropped += 1
        except Exception:
            # Monitoring must never interfere with the host application.
            return

    def _client_info(self) -> dict[str, Any]:
        return {
            "app_name": self.app_name,
            "language": self.language,
            "framework": self.framework,
            "sdk_version": __version__,
            "sampling_rate": self.sampling_rate,
        }

    def _build_payload(self, records: list[dict[str, Any]]) -> bytes:
        payload = {"batch_id": uuid.uuid4().hex, "client": self._client_info(), "records": records}
        return gzip.compress(json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8"))

    def _send_batch(self, records: list[dict[str, Any]]) -> bool:
        try:
            body = self._build_payload(records)
        except Exception:
            return False
        headers = {
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
            "X-API-Key": self.api_key,
            "User-Agent": f"apimon-sdk-python/{__version__}",
        }
        for attempt in range(self.max_retries + 1):
            try:
                request = urllib.request.Request(self.endpoint, data=body, headers=headers, method="POST")
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    if 200 <= response.status < 300:
                        return True
            except Exception:
                pass
            if attempt < self.max_retries:
                self._stop.wait(0.25 * (2**attempt))
        return False

    def _drain(self, limit: int | None = None) -> list[dict[str, Any]]:
        batch: list[dict[str, Any]] = []
        while limit is None or len(batch) < limit:
            try:
                batch.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return batch

    def _complete(self, count: int) -> None:
        if count <= 0:
            return
        with self._pending_condition:
            self._pending = max(0, self._pending - count)
            self._pending_condition.notify_all()

    def _run(self) -> None:
        try:
            # Initial heartbeat so the dashboard lists this app before its first request.
            self._send_batch([])
        except Exception:
            pass
        while True:
            try:
                batch: list[dict[str, Any]] = []
                deadline = time.monotonic() + self.flush_interval
                while len(batch) < self.batch_size:
                    if self._stop.is_set():
                        batch.extend(self._drain())
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        batch.append(self._queue.get(timeout=min(remaining, 0.2)))
                    except queue.Empty:
                        continue
                if batch:
                    try:
                        self._send_batch(batch)
                    finally:
                        self._complete(len(batch))
                if self._stop.is_set():
                    leftover = self._drain()
                    if leftover:
                        try:
                            self._send_batch(leftover)
                        finally:
                            self._complete(len(leftover))
                    break
            except Exception:
                # Defensive: keep the reporter thread alive and silent.
                time.sleep(0.1)

    def flush(self, timeout: float = 2.0) -> None:
        """Wait briefly for queued records to be sent (useful in tests and shutdown hooks)."""
        try:
            deadline = time.monotonic() + max(0.0, timeout)
            with self._pending_condition:
                while self._pending > 0:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._pending_condition.wait(timeout=remaining)
        except Exception:
            return

    def close(self, timeout: float = 2.0) -> None:
        try:
            self._stop.set()
            if self._thread.is_alive():
                self._thread.join(timeout=timeout)
        except Exception:
            return
