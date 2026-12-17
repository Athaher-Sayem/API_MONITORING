from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from apimon import __version__
from apimon.core.branding import PRODUCT_NAME
from apimon.core.config import Settings, get_settings
from apimon.core.errors import AppError, NotFoundError, error_envelope
from apimon.core.logging import configure_logging
from apimon.core.security.crypto import SecretBox
from apimon.core.security.rate_limit import SlidingWindowLimiter

logger = logging.getLogger("apimon.main")


def _package_web_dir() -> Path:
    return Path(__file__).resolve().parent / "web"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from apimon.db.engine import create_engine_and_session, init_db

        settings.ensure_dirs()
        engine, session_factory = create_engine_and_session(settings)
        await init_db(engine)
        from apimon.discovery.service import recover_interrupted_discovery_runs

        recovered_discovery_runs = await recover_interrupted_discovery_runs(session_factory)
        if recovered_discovery_runs:
            logger.warning("Marked %d interrupted discovery run(s) as failed", recovered_discovery_runs)
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.secret_box = SecretBox.from_settings(settings)
        if settings.demo_mode:
            from apimon.demo import ensure_demo_seeded

            await ensure_demo_seeded(session_factory, settings, app.state.secret_box)
        runtime = None
        if settings.enable_background:
            from apimon.runtime import Runtime

            runtime = Runtime(app)
            await runtime.start()
            app.state.runtime = runtime
        from apimon.discovery.runner import DiscoveryRunner

        event_bus = getattr(runtime, "event_bus", None) if runtime is not None else None
        discovery_runner = DiscoveryRunner(
            session_factory,
            settings,
            getattr(app.state, "secret_box", None),
            event_bus=event_bus,
        )
        app.state.discovery_runner = discovery_runner
        if runtime is not None:
            runtime.start_discovery_worker(discovery_runner)
        try:
            yield
        finally:
            await discovery_runner.shutdown()
            if runtime is not None:
                await runtime.stop()
            await engine.dispose()

    app = FastAPI(
        title=f"{PRODUCT_NAME} API",
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.login_limiter = SlidingWindowLimiter(max_events=5, window_seconds=300)
    app.state.ingest_limiter = SlidingWindowLimiter(
        max_events=max(1, settings.ingest_rate_limit_per_minute), window_seconds=60
    )
    app.state.runtime = None

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", "X-CSRF-Token", "X-API-Key", "Authorization"],
        )

    @app.middleware("http")
    async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = request.headers.get("X-Request-ID") or uuid4().hex
        request.state.request_id = request_id
        response: Response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.url.path.startswith("/api/") and not request.url.path.startswith("/api/docs"):
            response.headers.setdefault("Cache-Control", "no-store")
        if "text/html" in response.headers.get("content-type", ""):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                "img-src 'self' data: blob: https://fastapi.tiangolo.com; font-src 'self' data:; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'",
            )
        return response

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError):  # type: ignore[no-untyped-def]
        request_id = getattr(request.state, "request_id", None)
        return JSONResponse(
            error_envelope(exc, request_id=request_id), status_code=exc.status_code, headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):  # type: ignore[no-untyped-def]
        details = [
            {"field": ".".join(str(part) for part in err.get("loc", [])[1:]), "message": err.get("msg", "Invalid value")}
            for err in exc.errors()
        ]
        error = AppError("validation_error", "Request validation failed", status_code=422, details=details)
        return JSONResponse(error_envelope(error, request_id=getattr(request.state, "request_id", None)), status_code=422)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception):  # type: ignore[no-untyped-def]
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        error = AppError("internal_error", "An unexpected error occurred", status_code=500)
        return JSONResponse(error_envelope(error, request_id=getattr(request.state, "request_id", None)), status_code=500)

    from apimon.api.routers import audit, auth, health, users

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(audit.router)

    _register_feature_routers(app)

    web_dir = _package_web_dir()
    assets_dir = web_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/api/v1/branding", tags=["meta"])
    async def branding(request: Request) -> dict:
        return await get_public_branding(request)

    @app.api_route("/{full_path:path}", methods=["GET"], include_in_schema=False)
    async def spa_fallback(full_path: str):
        if full_path.startswith(("api/", "ingest/", "healthz", "readyz")):
            raise NotFoundError("Route", full_path)
        index = web_dir / "index.html"
        if index.exists():
            return FileResponse(index)
        return HTMLResponse(
            "<!doctype html><html><head><title>APIMon</title></head>"
            "<body><div id=\"root\">APIMon dashboard is not built yet.</div></body></html>"
        )

    return app


async def get_public_branding(request: Request) -> dict:
    """Public branding including white-label overrides and live license status."""
    from apimon.core.branding_service import build_branding_payload, fallback_branding_payload

    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        return fallback_branding_payload()
    try:
        async with session_factory() as session:
            return await build_branding_payload(session, request.app.state.settings)
    except Exception:
        return fallback_branding_payload()


def _register_feature_routers(app: FastAPI) -> None:
    """Register routers from later phases when their modules are present."""
    optional = [
        ("apimon.api.routers.projects", "router"),
        ("apimon.api.routers.scans", "router"),
        ("apimon.api.routers.webhooks", "router"),
        ("apimon.api.routers.endpoints", "router"),
        ("apimon.api.routers.metrics", "router"),
        ("apimon.api.routers.incidents", "router"),
        ("apimon.api.routers.alerts", "router"),
        ("apimon.api.routers.maintenance", "router"),
        ("apimon.api.routers.reports", "router"),
        ("apimon.api.routers.settings", "router"),
        ("apimon.api.routers.ingest", "router"),
        ("apimon.api.routers.realtime", "router"),
        ("apimon.api.routers.api_keys", "router"),
        ("apimon.api.routers.real_traffic", "router"),
        ("apimon.api.routers.license", "router"),
        ("apimon.api.routers.system", "router"),
        ("apimon.api.routers.status_page", "router"),
        ("apimon.api.routers.discovery", "router"),
    ]
    import importlib

    for module_name, attr in optional:
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError as exc:
            if exc.name == module_name:
                continue
            raise
        router = getattr(module, attr, None)
        if router is not None:
            app.include_router(router)


app = create_app()
