from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from .client import APIMonClient
from .route import normalize_route_pattern


def _asgi_route(scope: dict[str, Any]) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None)
    if path:
        return normalize_route_pattern(str(path))
    return normalize_route_pattern(str(scope.get("path") or "/"))


class APIMonMiddleware:
    """ASGI middleware for FastAPI and Starlette.

    Usage:
        app.add_middleware(APIMonMiddleware, api_key="apm_sdk_...", endpoint="https://apimon.example.com", app_name="orders-api", framework="fastapi")
    or share a client:
        app.add_middleware(APIMonMiddleware, client=client)
    """

    def __init__(
        self,
        app: Callable,
        *,
        client: APIMonClient | None = None,
        api_key: str | None = None,
        endpoint: str = "http://127.0.0.1:8000/ingest/v1/batch",
        app_name: str = "fastapi-app",
        framework: str | None = "fastapi",
        **client_options: Any,
    ) -> None:
        self.app = app
        if client is not None:
            self.client = client
        else:
            if not api_key:
                raise ValueError("APIMonMiddleware requires either client=... or api_key=...")
            self.client = APIMonClient(api_key, endpoint=endpoint, app_name=app_name, framework=framework or "fastapi", **client_options)

    async def __call__(self, scope: dict[str, Any], receive: Callable, send: Callable) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status_code = 500
        response_size = 0
        request_size = 0
        for header_name, header_value in scope.get("headers") or []:
            if header_name.lower() == b"content-length":
                try:
                    request_size = int(header_value)
                except ValueError:
                    request_size = 0

        async def send_wrapper(message: dict[str, Any]) -> None:
            nonlocal status_code, response_size
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
            elif message.get("type") == "http.response.body":
                response_size += len(message.get("body") or b"")
            await send(message)

        error_class: str | None = None
        error_message: str | None = None
        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            error_class = type(exc).__name__
            error_message = str(exc)[:300]
            raise
        finally:
            try:
                duration_ms = (time.perf_counter() - started) * 1000.0
                self.client.record(
                    method=str(scope.get("method") or "GET"),
                    route=_asgi_route(scope),
                    status_code=status_code,
                    duration_ms=duration_ms,
                    request_size=request_size,
                    response_size=response_size,
                    error_class=error_class,
                    error_message=error_message,
                )
            except Exception:
                pass


class APIMonWSGIMiddleware:
    """WSGI middleware for Flask and Django. Same non-blocking client underneath."""

    def __init__(
        self,
        app: Callable,
        *,
        client: APIMonClient | None = None,
        api_key: str | None = None,
        endpoint: str = "http://127.0.0.1:8000/ingest/v1/batch",
        app_name: str = "wsgi-app",
        framework: str | None = None,
        **client_options: Any,
    ) -> None:
        self.app = app
        if client is not None:
            self.client = client
        else:
            if not api_key:
                raise ValueError("APIMonWSGIMiddleware requires either client=... or api_key=...")
            self.client = APIMonClient(api_key, endpoint=endpoint, app_name=app_name, framework=framework, **client_options)

    def __call__(self, environ: dict[str, Any], start_response: Callable) -> Any:
        started = time.perf_counter()
        status_holder = {"code": 500}
        size_holder = {"response": 0}
        method = str(environ.get("REQUEST_METHOD") or "GET")
        path = str(environ.get("PATH_INFO") or "/")
        try:
            request_size = int(environ.get("CONTENT_LENGTH") or 0)
        except (TypeError, ValueError):
            request_size = 0

        def tracking_start_response(status: str, headers: list, exc_info: Any = None) -> Any:
            try:
                status_holder["code"] = int(str(status).split(" ", 1)[0])
            except (ValueError, IndexError):
                status_holder["code"] = 500
            return start_response(status, headers, exc_info)

        def record(error_class: str | None = None, error_message: str | None = None) -> None:
            try:
                self.client.record(
                    method=method,
                    route=normalize_route_pattern(path),
                    status_code=status_holder["code"],
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                    request_size=request_size,
                    response_size=size_holder["response"],
                    error_class=error_class,
                    error_message=error_message,
                )
            except Exception:
                pass

        try:
            result = self.app(environ, tracking_start_response)
        except Exception as exc:
            record(type(exc).__name__, str(exc)[:300])
            raise

        if isinstance(result, (list, tuple)):
            for chunk in result:
                size_holder["response"] += len(chunk)
            record()
            return result

        def generate() -> Any:
            error_class: str | None = None
            error_message: str | None = None
            try:
                for chunk in result:
                    size_holder["response"] += len(chunk)
                    yield chunk
            except Exception as exc:
                error_class = type(exc).__name__
                error_message = str(exc)[:300]
                raise
            finally:
                close = getattr(result, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:
                        pass
                record(error_class, error_message)

        return generate()


def init_apimon(app: Any, *, api_key: str, **options: Any) -> APIMonClient:
    """Convenience for FastAPI/Starlette apps: create a shared client and install middleware."""
    client_options = {key: options.pop(key) for key in list(options) if key in {"endpoint", "app_name", "framework", "sampling_rate", "ignore_paths", "capture_headers", "capture_body", "max_queue_size", "batch_size", "flush_interval", "timeout", "max_retries"}}
    client = APIMonClient(api_key, **client_options)
    app.add_middleware(APIMonMiddleware, client=client)
    return client


def instrument_wsgi(app: Callable, *, api_key: str, **options: Any) -> APIMonWSGIMiddleware:
    """Wrap a Flask or Django WSGI application."""
    wrapped = APIMonWSGIMiddleware(app, api_key=api_key, **options)
    return wrapped
