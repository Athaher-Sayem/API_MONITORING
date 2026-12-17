from __future__ import annotations

import asyncio
import base64
import importlib.util
import logging
import time
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apimon.core.auth import add_audit
from apimon.core.config import Settings
from apimon.core.errors import AppError, ConflictError, NotFoundError
from apimon.core.project_auth import decrypt_auth
from apimon.core.security.crypto import SecretBox
from apimon.core.time import isoformat, utcnow
from apimon.db.models import (
    DiscoveryCandidate,
    DiscoveryRun,
    Endpoint,
    EndpointConfig,
    Project,
)
from apimon.discovery.baseline import probe_baselines
from apimon.discovery.browser_crawler import browser_available, discover_with_browser
from apimon.discovery.cluster import cluster_observations, derive_group_name
from apimon.discovery.fetcher import SafeFetcher
from apimon.discovery.js_analyzer import analyze_js_bundles
from apimon.discovery.models import (
    BrowserDiscoveryResult,
    ClusteredEndpoint,
    DiscoveryOptions,
    DiscoveryOutcome,
    ObservedEndpoint,
    ProgressCallback,
)
from apimon.discovery.scope import (
    DiscoveryScope,
    check_dns_txt,
    default_scope_for_url,
    get_scope,
    html_contains_verification_token,
    normalize_start_url,
    save_scope,
    url_host,
    url_origin,
    verification_instructions,
)
from apimon.discovery.scoring import finalize_candidates
from apimon.discovery.static_fetch import discover_static
from apimon.scanner.persistence import create_endpoint_from_dict, default_config_values

logger = logging.getLogger("apimon.discovery.service")

SAFE_METHODS = {"GET", "HEAD"}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
VALID_METHODS = SAFE_METHODS | WRITE_METHODS
UPDATEABLE_ENDPOINT_FIELDS = ("description", "auth_required", "parameters", "confidence", "tags")


class _Cancelled(Exception):
    pass


def build_auth_headers(project: Project, box: SecretBox | None) -> dict[str, str]:
    if box is None or not project.auth_config_encrypted or project.auth_type == "none":
        return {}
    auth = decrypt_auth(box, project.auth_config_encrypted)
    if not auth:
        return {}
    headers: dict[str, str] = {}
    if project.auth_type == "bearer" and auth.get("token"):
        headers["Authorization"] = f"Bearer {auth['token']}"
    elif project.auth_type == "basic":
        raw = f"{auth.get('username', '')}:{auth.get('password', '')}".encode()
        headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
    elif project.auth_type == "api_key" and auth.get("value") and auth.get("in") != "query":
        headers[str(auth.get("name") or "X-API-Key")] = str(auth["value"])
    return headers


async def _publish(event_bus: Any, event: dict[str, Any]) -> None:
    if event_bus is None:
        return
    try:
        await event_bus.publish(event)
    except Exception:  # pragma: no cover - event delivery must never break a run
        logger.exception("Failed to publish discovery event")


async def _notify(progress: ProgressCallback | None, stage: str, percent: int, message: str) -> None:
    if progress is None:
        return
    result = progress(stage, percent, message)
    if asyncio.iscoroutine(result):
        await result


def _sanitize_options(raw: Any) -> DiscoveryOptions:
    defaults = DiscoveryOptions()
    if not isinstance(raw, dict):
        return defaults
    allowed = set(defaults.__dataclass_fields__.keys())
    values = {key: value for key, value in raw.items() if key in allowed}
    try:
        options = DiscoveryOptions(**values)
    except TypeError:
        return defaults
    options.mode = options.mode if options.mode in {"auto", "static", "browser"} else "auto"
    options.max_pages = max(1, min(25, int(options.max_pages)))
    options.max_scripts = max(1, min(80, int(options.max_scripts)))
    options.max_probes = max(0, min(120, int(options.max_probes)))
    options.max_requests = max(1, min(1000, int(options.max_requests)))
    options.max_browser_pages = max(1, min(15, int(options.max_browser_pages)))
    return options


async def discover_site(
    start_url: str,
    base_url: str,
    scope: DiscoveryScope,
    settings: Settings,
    options: DiscoveryOptions,
    *,
    auth_headers: dict[str, str] | None = None,
    progress: ProgressCallback | None = None,
) -> DiscoveryOutcome:
    """Run static, JS-bundle, optional browser, clustering, probing and scoring against a site."""
    outcome = DiscoveryOutcome(start_url=start_url, base_url=base_url or url_origin(start_url))
    warnings: list[str] = []
    observed: list[ObservedEndpoint] = []
    fetcher = SafeFetcher(
        scope,
        settings,
        max_requests=options.max_requests,
        auth_headers=auth_headers,
    )
    browser_result = BrowserDiscoveryResult()
    baseline_map: dict[tuple[str, str], dict[str, Any]] = {}
    baseline_stats: dict[str, Any] = {"probed": 0, "skipped_budget": 0, "soft_404": 0, "auth_required": 0}
    static_result = None
    js_result = None
    async with fetcher:
        await _notify(progress, "pages", 8, "Fetching homepage, sitemap, forms and OpenAPI specs")
        static_result = await discover_static(fetcher, start_url, scope, options)
        warnings.extend(static_result.warnings)
        observed.extend(static_result.observed)

        await _notify(progress, "scripts", 32, f"Analyzing {len(static_result.scripts)} JavaScript bundle(s)")
        js_result = await analyze_js_bundles(fetcher, base_url, static_result.scripts, scope, options)
        warnings.extend(js_result.warnings)
        observed.extend(js_result.observed)

        if options.mode in {"auto", "browser"}:
            if not scope.verified:
                warnings.append(
                    "Domain ownership is not verified yet; deep browser scan skipped. "
                    "Verify the domain to unlock browser discovery, baseline probing and monitoring."
                )
            elif not browser_available():
                if options.mode == "browser":
                    warnings.append(
                        "Browser deep scan requested but Playwright is not installed; used static + "
                        "JavaScript bundle analysis instead. Install with: pip install 'apimon[webscan]' "
                        "&& playwright install chromium"
                    )
                else:
                    warnings.append(
                        "Browser deep scan unavailable (Playwright is not installed); used static + "
                        "JavaScript bundle analysis."
                    )
            else:
                await _notify(progress, "browser", 52, "Rendering pages in a sandboxed headless browser")
                browser_result = await discover_with_browser(
                    start_url,
                    scope,
                    settings,
                    auth_headers=auth_headers,
                    max_pages=options.max_browser_pages,
                )
                warnings.extend(browser_result.warnings)
                observed.extend(browser_result.observed)

        scoped_observed = [
            item
            for item in observed
            if not item.source_url or scope.contains_url(item.source_url) or item.source_url.startswith("/")
        ]
        await _notify(progress, "clustering", 68, "Merging, templating and deduplicating discovered endpoints")
        clustered = cluster_observations(scoped_observed)

        if options.probe:
            if not scope.verified:
                warnings.append("Skipped baseline GET/HEAD probes: verify domain ownership first.")
            else:
                safe_count = sum(1 for item in clustered if item.method.upper() in SAFE_METHODS)
                await _notify(progress, "probing", 78, f"Safely probing {safe_count} GET/HEAD endpoint(s)")
                try:
                    baseline_map, baseline_stats = await probe_baselines(
                        fetcher, clustered, outcome.base_url, options
                    )
                except Exception as exc:  # pragma: no cover - defensive
                    logger.exception("Baseline probing failed")
                    warnings.append(f"Baseline probing stopped early: {type(exc).__name__}")

        await _notify(progress, "scoring", 90, "Scoring confidence and preparing your API catalog")
        finalized = finalize_candidates(clustered, baseline_map, base_url=outcome.base_url)

    assert static_result is not None and js_result is not None  # for type checkers
    source_counts: dict[str, int] = {}
    for candidate in finalized:
        for entry in candidate.evidence:
            source = str(entry.get("source_type") or "unknown")
            source_counts[source] = source_counts.get(source, 0) + 1
    confidence_counts = {"high": 0, "medium": 0, "low": 0}
    for candidate in finalized:
        confidence_counts[candidate.confidence] = confidence_counts.get(candidate.confidence, 0) + 1

    outcome.candidates = finalized
    outcome.warnings = list(dict.fromkeys(warnings))
    outcome.mode_used = "browser+static+js" if browser_result.used else "static+js"
    outcome.stats = {
        "mode_requested": options.mode,
        "mode_used": outcome.mode_used,
        "scope_verified": scope.verified,
        "pages_fetched": static_result.pages_fetched,
        "pages_discovered": len(set(static_result.pages)),
        "specs_probed": static_result.specs_probed,
        "specs_found": len(static_result.specs_found),
        "spec_urls": static_result.specs_found[:5],
        "scripts_found": len(static_result.scripts),
        "bundles_analyzed": js_result.bundles_analyzed,
        "browser_used": browser_result.used,
        "browser_pages": len(browser_result.pages_visited),
        "observations": len(scoped_observed),
        "requests_made": fetcher.requests_made,
        "baseline": baseline_stats,
        "sources": source_counts,
        "by_confidence": confidence_counts,
        "auth_required": sum(1 for item in finalized if item.auth_required),
        "soft_404": sum(1 for item in finalized if (item.baseline or {}).get("soft_404")),
        "candidates": len(finalized),
    }
    return outcome


async def create_discovery_run(
    session: AsyncSession,
    project: Project,
    settings: Settings,
    url: str,
    *,
    mode: str = "auto",
    probe: bool = True,
    max_pages: int = 8,
    max_scripts: int = 20,
    max_probes: int = 30,
    max_requests: int = 160,
    max_browser_pages: int = 5,
    trigger: str = "manual",
    audit_user_id: UUID | None = None,
    ip_address: str | None = None,
) -> DiscoveryRun:
    clean_url, origin = normalize_start_url(url)
    host = url_host(clean_url)
    scope = await get_scope(session, project, settings)
    new_scope = not scope.hosts or not scope.contains_host(host)
    if new_scope:
        scope = default_scope_for_url(clean_url)
        if settings.test_mode or settings.demo_mode:
            scope.verified = True
            scope.verification_method = "test_mode" if settings.test_mode else "demo_mode"
            scope.verified_at = isoformat(utcnow())
        await save_scope(session, project.id, scope)
    if not project.base_url or url_host(project.base_url) != host:
        project.base_url = origin
    options = _sanitize_options(
        {
            "mode": mode,
            "probe": probe,
            "max_pages": max_pages,
            "max_scripts": max_scripts,
            "max_probes": max_probes,
            "max_requests": max_requests,
            "max_browser_pages": max_browser_pages,
        }
    )
    run = DiscoveryRun(
        project_id=project.id,
        start_url=clean_url,
        base_url=origin,
        mode=options.mode,
        status="queued",
        stats={
            "options": options.__dict__.copy(),
            "trigger": trigger,
            "progress": {"stage": "queued", "percent": 0, "message": "Discovery queued"},
        },
        warnings=[],
    )
    session.add(run)
    await session.flush()
    add_audit(
        session,
        action="discovery.started",
        user_id=audit_user_id,
        entity_type="discovery_run",
        entity_id=run.id,
        ip_address=ip_address,
        details={"project_id": str(project.id), "url": clean_url, "mode": options.mode, "trigger": trigger},
    )
    await session.commit()
    await session.refresh(run)
    return run


async def _is_cancelled(session_factory: async_sessionmaker[AsyncSession], run_id: UUID) -> bool:
    async with session_factory() as session:
        status = await session.scalar(select(DiscoveryRun.status).where(DiscoveryRun.id == run_id))
        return status == "cancelled" or status is None


def _params_key(parameters: list[dict[str, Any]] | None) -> tuple:
    items = []
    for param in parameters or []:
        if not isinstance(param, dict):
            continue
        items.append(
            (
                str(param.get("name") or ""),
                str(param.get("in") or "query"),
                bool(param.get("required", False)),
            )
        )
    return tuple(sorted(items))


def _cluster_differs(cluster: ClusteredEndpoint, endpoint: Endpoint) -> bool:
    if (cluster.description or None) != (endpoint.description or None):
        return True
    if cluster.auth_required is not None and cluster.auth_required != endpoint.auth_required:
        return True
    if _params_key(cluster.parameters) != _params_key(endpoint.parameters):
        return True
    return False


def _framework_for(candidate: DiscoveryCandidate) -> str:
    sources = {str(item.get("source_type")) for item in candidate.evidence or [] if isinstance(item, dict)}
    if "openapi" in sources:
        return "openapi"
    if "browser" in sources:
        return "browser"
    if "form" in sources:
        return "html-form"
    if "js_call" in sources or "js_literal" in sources:
        return "javascript"
    if "link" in sources:
        return "link"
    return "url_discovery"


async def execute_discovery_run(
    run_id: UUID,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    box: SecretBox | None = None,
    event_bus: Any = None,
) -> None:
    started = time.perf_counter()
    try:
        async with session_factory() as session:
            run = await session.get(DiscoveryRun, run_id)
            if run is None or run.status != "queued":
                return
            project = await session.get(Project, run.project_id)
            if project is None or project.deleted_at is not None:
                run.status = "failed"
                run.error = "Project no longer exists"
                run.finished_at = utcnow()
                await session.commit()
                return
            run.status = "running"
            run.started_at = utcnow()
            run.stats = {
                **(run.stats or {}),
                "progress": {"stage": "starting", "percent": 3, "message": "Starting discovery"},
            }
            await session.commit()
            project_id = project.id
            start_url = run.start_url
            base_url = run.base_url or url_origin(start_url) or start_url
            options = _sanitize_options((run.stats or {}).get("options"))
            trigger = str((run.stats or {}).get("trigger") or "manual")
            scope = await get_scope(session, project, settings)
            auth_headers = build_auth_headers(project, box)
            auth_configured = project.auth_type != "none" and bool(project.auth_config_encrypted)

        async def progress(stage: str, percent: int, message: str) -> None:
            if await _is_cancelled(session_factory, run_id):
                raise _Cancelled()
            async with session_factory() as progress_session:
                current = await progress_session.get(DiscoveryRun, run_id)
                if current is None or current.status == "cancelled":
                    raise _Cancelled()
                current.stats = {
                    **(current.stats or {}),
                    "progress": {"stage": stage, "percent": percent, "message": message},
                }
                await progress_session.commit()
            await _publish(
                event_bus,
                {
                    "type": "discovery.progress",
                    "project_id": str(project_id),
                    "run_id": str(run_id),
                    "stage": stage,
                    "percent": percent,
                    "message": message,
                    "at": isoformat(utcnow()),
                },
            )

        outcome = await discover_site(
            start_url,
            base_url,
            scope,
            settings,
            options,
            auth_headers=auth_headers,
            progress=progress,
        )
        if await _is_cancelled(session_factory, run_id):
            return

        async with session_factory() as session:
            run = await session.get(DiscoveryRun, run_id)
            if run is None or run.status == "cancelled":
                return
            project = await session.get(Project, run.project_id)
            if project is None:
                run.status = "failed"
                run.error = "Project no longer exists"
                run.finished_at = utcnow()
                await session.commit()
                return
            existing = list(
                (
                    await session.execute(
                        select(Endpoint).where(Endpoint.project_id == project.id, Endpoint.deleted_at.is_(None))
                    )
                )
                .scalars()
                .all()
            )
            existing_by_key = {(endpoint.method.upper(), endpoint.path): endpoint for endpoint in existing}
            discovered_keys: set[tuple[str, str]] = set()
            added = changed = unchanged = removed = 0
            requested = set()
            for cluster in outcome.candidates:
                method = cluster.method.upper()
                if method not in VALID_METHODS:
                    continue
                path = cluster.path
                key = (method, path)
                discovered_keys.add(key)
                requested.add(key)
                existing_endpoint = existing_by_key.get(key)
                if existing_endpoint is None:
                    change_type = "added"
                    added += 1
                elif existing_endpoint.source_origin == "url_discovery" and _cluster_differs(cluster, existing_endpoint):
                    change_type = "changed"
                    changed += 1
                else:
                    change_type = "unchanged"
                    unchanged += 1
                session.add(
                    DiscoveryCandidate(
                        run_id=run.id,
                        project_id=project.id,
                        method=method,
                        path=path,
                        name=cluster.name,
                        description=cluster.description,
                        auth_required=cluster.auth_required,
                        confidence=cluster.confidence,
                        source_origin="url_discovery",
                        tags=list(cluster.tags),
                        parameters=list(cluster.parameters),
                        evidence=list(cluster.evidence),
                        baseline=cluster.baseline,
                        change_type=change_type,
                        existing_endpoint_id=existing_endpoint.id if existing_endpoint is not None else None,
                        approval_status="pending" if change_type in {"added", "changed"} else "monitored",
                    )
                )
            for endpoint in existing:
                if endpoint.source_origin != "url_discovery":
                    continue
                key = (endpoint.method.upper(), endpoint.path)
                if key in requested:
                    continue
                removed += 1
                session.add(
                    DiscoveryCandidate(
                        run_id=run.id,
                        project_id=project.id,
                        method=endpoint.method.upper(),
                        path=endpoint.path,
                        name=endpoint.name,
                        description=endpoint.description,
                        auth_required=endpoint.auth_required,
                        confidence=endpoint.confidence,
                        source_origin="url_discovery",
                        tags=list(endpoint.tags or []),
                        parameters=list(endpoint.parameters or []),
                        evidence=[
                            {
                                "source_type": "catalog",
                                "source_url": outcome.start_url,
                                "snippet": "Present in the catalog from an earlier URL discovery run but not found in this scan",
                            }
                        ],
                        baseline=None,
                        change_type="removed",
                        existing_endpoint_id=endpoint.id,
                        approval_status="pending",
                    )
                )
            run.stats = {
                **(run.stats or {}),
                **outcome.stats,
                "trigger": trigger,
                "auth_configured": auth_configured,
                "changes": {
                    "added": added,
                    "changed": changed,
                    "unchanged": unchanged,
                    "removed": removed,
                },
                "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
                "progress": {"stage": "completed", "percent": 100, "message": "Discovery complete"},
            }
            run.warnings = outcome.warnings
            run.discovered_count = len(outcome.candidates)
            run.status = "completed"
            run.finished_at = utcnow()
            await session.commit()
        await _publish(
            event_bus,
            {
                "type": "discovery.completed",
                "project_id": str(project_id),
                "run_id": str(run_id),
                "discovered": len(outcome.candidates),
                "added": added,
                "changed": changed,
                "removed": removed,
                "at": isoformat(utcnow()),
            },
        )
    except _Cancelled:
        return
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.exception("Discovery run %s failed", run_id)
        try:
            async with session_factory() as session:
                run = await session.get(DiscoveryRun, run_id)
                if run is not None and run.status not in {"completed", "cancelled"}:
                    run.status = "failed"
                    run.error = f"Discovery failed: {type(exc).__name__}"
                    run.finished_at = utcnow()
                    run.stats = {
                        **(run.stats or {}),
                        "progress": {"stage": "failed", "percent": 100, "message": run.error},
                        "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
                    }
                    await session.commit()
        except Exception:  # pragma: no cover - defensive
            logger.exception("Could not record discovery failure for %s", run_id)
        await _publish(
            event_bus,
            {
                "type": "discovery.failed",
                "project_id": str(project_id) if "project_id" in locals() else None,
                "run_id": str(run_id),
                "error": f"Discovery failed: {type(exc).__name__}",
                "at": isoformat(utcnow()),
            },
        )


async def verify_domain(
    session: AsyncSession,
    project: Project,
    settings: Settings,
    box: SecretBox | None = None,
) -> tuple[DiscoveryScope, str | None]:
    scope = await get_scope(session, project, settings)
    if not scope.hosts:
        raise AppError(
            "missing_scope",
            "Run a URL discovery first to establish which website belongs to this project.",
            status_code=422,
        )
    if scope.verified:
        return scope, scope.verification_method or "previously_verified"
    if settings.test_mode or settings.demo_mode:
        scope.verified = True
        scope.verified_at = isoformat(utcnow())
        scope.verification_method = "test_mode" if settings.test_mode else "demo_mode"
        await save_scope(session, project.id, scope)
        await session.commit()
        return scope, scope.verification_method

    latest_run = (
        await session.execute(
            select(DiscoveryRun).where(DiscoveryRun.project_id == project.id).order_by(DiscoveryRun.created_at.desc()).limit(1)
        )
    ).scalar_one_or_none()
    origin = url_origin(project.base_url or "") or url_origin(latest_run.start_url if latest_run else "") or ""
    if not origin:
        raise AppError("missing_base_url", "Set a base URL before verifying domain ownership", status_code=422)
    token = scope.verification_token
    if not token:
        scope = default_scope_for_url(origin + "/")
        token = scope.verification_token
        scope.hosts = list(scope.hosts) or [url_host(origin)]
    method: str | None = None
    auth_headers = build_auth_headers(project, box)
    fetcher = SafeFetcher(scope, settings, max_requests=8, auth_headers=auth_headers)
    home_urls = [origin + "/"]
    if latest_run is not None and latest_run.start_url not in home_urls and url_origin(latest_run.start_url) == origin:
        home_urls.append(latest_run.start_url)
    async with fetcher:
        for home_url in home_urls:
            response = await fetcher.fetch(home_url, use_robots=False, max_bytes=600_000)
            if response.error is None and response.content and html_contains_verification_token(response.text, token):
                method = "html_meta"
                break
        if method is None:
            file_url = origin + "/.well-known/apimon-verification.txt"
            response = await fetcher.fetch(file_url, use_robots=False, max_bytes=20_000, accept="text/plain,*/*;q=0.2")
            if response.error is None and response.status_code == 200 and token in response.text:
                method = "verification_file"
        if method is None and importlib.util.find_spec("dns") is not None:
            primary = scope.primary_host
            for candidate_host in dict.fromkeys([primary, primary[4:] if primary.startswith("www.") else primary]):
                try:
                    if await asyncio.wait_for(check_dns_txt(candidate_host, token), timeout=6.0):
                        method = "dns_txt"
                        break
                except Exception:
                    continue
    if method is not None:
        scope.verified = True
        scope.verified_at = isoformat(utcnow())
        scope.verification_method = method
        await save_scope(session, project.id, scope)
        await session.commit()
    return scope, method


def verification_payload(project: Project, scope: DiscoveryScope, settings: Settings) -> dict[str, Any]:
    host = scope.primary_host or (url_host(project.base_url or "") if project.base_url else "")
    has_scope = bool(scope.hosts)
    payload: dict[str, Any] = {
        **scope.public_dict(),
        "verification_instructions": verification_instructions(host, scope.verification_token),
        "verification_required": not scope.verified,
        "needs_scope": not has_scope,
        "browser_available": browser_available(),
        "auto_verified": bool(settings.test_mode or settings.demo_mode),
    }
    return payload


def _next_run_at() -> Any:
    return utcnow() + timedelta(seconds=5)


async def apply_discovery_candidates(
    session: AsyncSession,
    run: DiscoveryRun,
    project: Project,
    settings: Settings,
    *,
    candidate_ids: list[UUID] | None = None,
    activate: bool = True,
    activate_unsafe: bool = False,
    audit_user_id: UUID | None = None,
    ip_address: str | None = None,
) -> dict[str, Any]:
    candidates = list(
        (
            await session.execute(
                select(DiscoveryCandidate)
                .where(DiscoveryCandidate.run_id == run.id)
                .order_by(DiscoveryCandidate.path.asc(), DiscoveryCandidate.method.asc())
            )
        )
        .scalars()
        .all()
    )
    if candidate_ids is not None:
        wanted = {str(item) for item in candidate_ids}
        selected = [item for item in candidates if str(item.id) in wanted]
        missing = wanted - {str(item.id) for item in selected}
        if missing:
            raise AppError(
                "invalid_candidate",
                "One or more candidates do not belong to this discovery run",
                status_code=422,
                details={"missing": sorted(missing)},
            )
    else:
        selected = [
            item
            for item in candidates
            if item.approval_status == "pending"
            and item.change_type in {"added", "changed"}
            and item.method.upper() in SAFE_METHODS
        ]

    project_has_auth = project.auth_type != "none" and bool(project.auth_config_encrypted)
    now = utcnow()
    counts = {
        "selected": len(selected),
        "added": 0,
        "updated": 0,
        "activated": 0,
        "removed": 0,
        "needs_auth": 0,
        "paused": 0,
        "unchanged": 0,
    }
    # Only genuinely new endpoints consume license capacity.
    new_endpoint_count = 0
    for candidate in selected:
        if candidate.change_type == "removed":
            continue
        endpoint_id = candidate.existing_endpoint_id
        if endpoint_id is None:
            new_endpoint_count += 1
        else:
            existing = await session.get(Endpoint, endpoint_id)
            if existing is None or existing.deleted_at is not None:
                new_endpoint_count += 1
    if new_endpoint_count:
        from apimon.core.licensing import enforce_limit

        await enforce_limit(session, settings, "endpoints", additional=new_endpoint_count)

    service_cache: dict[str, Any] = {}
    group_cache: dict[tuple[UUID, str], Any] = {}
    for candidate in selected:
        method = candidate.method.upper()
        if method not in VALID_METHODS:
            continue
        if candidate.change_type == "removed":
            existing = await session.get(Endpoint, candidate.existing_endpoint_id) if candidate.existing_endpoint_id else None
            if existing is None:
                existing = (
                    await session.execute(
                        select(Endpoint).where(
                            Endpoint.project_id == project.id,
                            Endpoint.method == method,
                            Endpoint.path == candidate.path,
                            Endpoint.deleted_at.is_(None),
                        )
                    )
                ).scalar_one_or_none()
            if existing is not None and existing.deleted_at is None and existing.source_origin == "url_discovery":
                existing.deleted_at = now
                config = (
                    await session.execute(select(EndpointConfig).where(EndpointConfig.endpoint_id == existing.id))
                ).scalar_one_or_none()
                if config is not None:
                    config.is_paused = True
                    config.next_run_at = None
                    config.updated_at = now
                counts["removed"] += 1
            candidate.approval_status = "approved"
            candidate.reviewed_at = now
            continue

        existing = await session.get(Endpoint, candidate.existing_endpoint_id) if candidate.existing_endpoint_id else None
        if existing is not None and existing.deleted_at is not None:
            existing = None
        if existing is None:
            existing = (
                await session.execute(
                    select(Endpoint).where(
                        Endpoint.project_id == project.id,
                        Endpoint.method == method,
                        Endpoint.path == candidate.path,
                        Endpoint.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()

        data = {
            "method": method,
            "path": candidate.path,
            "name": candidate.name,
            "description": candidate.description,
            "auth_required": candidate.auth_required,
            "source_file": None,
            "source_line": None,
            "framework": _framework_for(candidate),
            "confidence": candidate.confidence,
            "tags": list(candidate.tags or []),
            "parameters": list(candidate.parameters or []),
            "related_tables": [],
            "service_name": project.name,
            "group_name": derive_group_name(candidate.path),
            "source_origin": "url_discovery",
        }
        if existing is None:
            endpoint = await create_endpoint_from_dict(
                session, project, data, service_cache=service_cache, group_cache=group_cache
            )
            counts["added"] += 1
        else:
            endpoint = existing
            if candidate.change_type == "changed" and existing.source_origin == "url_discovery":
                for field in UPDATEABLE_ENDPOINT_FIELDS:
                    setattr(existing, field, data[field])
                existing.updated_at = now
                counts["updated"] += 1
            elif candidate.approval_status == "monitored":
                counts["unchanged"] += 1
        config = (
            await session.execute(select(EndpointConfig).where(EndpointConfig.endpoint_id == endpoint.id))
        ).scalar_one_or_none()
        if config is None:
            defaults = default_config_values(method)
            config = EndpointConfig(endpoint_id=endpoint.id, **defaults)
            session.add(config)
        baseline = candidate.baseline or {}
        safe_method = method in SAFE_METHODS
        auth_required = bool(candidate.auth_required or baseline.get("auth_required") is True)
        needs_auth = auth_required and not project_has_auth
        expected = baseline.get("expected_status")
        if isinstance(expected, list) and expected and all(isinstance(code, int) for code in expected):
            if existing is None or existing.source_origin == "url_discovery":
                config.expected_status = sorted(set(expected))
        elif existing is None:
            config.expected_status = [200]
        soft_404 = bool(baseline.get("soft_404"))
        if safe_method or activate_unsafe:
            if activate and not needs_auth and not soft_404:
                config.is_paused = False
                if method not in SAFE_METHODS:
                    config.safety_acknowledged = True
                if config.next_run_at is None or (existing is not None and candidate.change_type == "changed"):
                    config.next_run_at = _next_run_at()
                counts["activated"] += 1
            else:
                config.is_paused = True
                config.next_run_at = None
                if activate and needs_auth:
                    counts["needs_auth"] += 1
                else:
                    counts["paused"] += 1
        else:
            # Write endpoints are catalogued but always paused unless explicitly acknowledged.
            config.is_paused = True
            config.next_run_at = None
            config.safety_acknowledged = False
            counts["paused"] += 1
        config.updated_at = now
        if existing is not None:
            existing.updated_at = now
        candidate.approval_status = "approved" if candidate.change_type != "unchanged" else "monitored"
        if candidate.change_type != "unchanged":
            candidate.reviewed_at = now
            run.applied_count = int(run.applied_count or 0) + 1

    add_audit(
        session,
        action="discovery.applied",
        user_id=audit_user_id,
        entity_type="discovery_run",
        entity_id=run.id,
        ip_address=ip_address,
        details={"project_id": str(project.id), **counts},
    )
    await session.flush()
    return counts


async def reject_discovery_candidates(
    session: AsyncSession,
    run: DiscoveryRun,
    *,
    candidate_ids: list[UUID] | None = None,
) -> dict[str, int]:
    stmt = select(DiscoveryCandidate).where(
        DiscoveryCandidate.run_id == run.id,
        DiscoveryCandidate.approval_status == "pending",
    )
    rows = list((await session.execute(stmt)).scalars().all())
    if candidate_ids is not None:
        wanted = {str(item) for item in candidate_ids}
        rows = [item for item in rows if str(item.id) in wanted]
    now = utcnow()
    for candidate in rows:
        candidate.approval_status = "rejected"
        candidate.reviewed_at = now
    await session.flush()
    return {"rejected": len(rows)}


async def cancel_discovery_run(session: AsyncSession, run: DiscoveryRun) -> DiscoveryRun:
    if run.status not in {"queued", "running"}:
        raise ConflictError("discovery_not_running", "Only queued or running discovery runs can be cancelled")
    run.status = "cancelled"
    run.finished_at = utcnow()
    run.stats = {
        **(run.stats or {}),
        "progress": {"stage": "cancelled", "percent": 100, "message": "Discovery cancelled"},
    }
    await session.flush()
    return run


def serialize_candidate(candidate: DiscoveryCandidate) -> dict[str, Any]:
    sources: list[str] = []
    for entry in candidate.evidence or []:
        if isinstance(entry, dict):
            source = str(entry.get("source_type") or "")
            if source and source not in sources:
                sources.append(source)
    method = (candidate.method or "GET").upper()
    baseline = candidate.baseline or {}
    safe_method = method in SAFE_METHODS
    soft_404 = bool(baseline.get("soft_404"))
    return {
        "id": str(candidate.id),
        "run_id": str(candidate.run_id),
        "project_id": str(candidate.project_id),
        "method": method,
        "path": candidate.path,
        "name": candidate.name,
        "description": candidate.description,
        "auth_required": candidate.auth_required,
        "confidence": candidate.confidence,
        "source_origin": candidate.source_origin,
        "tags": candidate.tags,
        "parameters": candidate.parameters,
        "evidence": candidate.evidence,
        "baseline": baseline or None,
        "change_type": candidate.change_type,
        "existing_endpoint_id": str(candidate.existing_endpoint_id) if candidate.existing_endpoint_id else None,
        "approval_status": candidate.approval_status,
        "sources": sources,
        "safe_method": safe_method,
        "soft_404": soft_404,
        "reviewed_at": isoformat(candidate.reviewed_at),
        "created_at": isoformat(candidate.created_at),
    }


def serialize_run(
    run: DiscoveryRun,
    candidates: list[DiscoveryCandidate] | None = None,
    *,
    scope: DiscoveryScope | None = None,
) -> dict[str, Any]:
    stats = dict(run.stats or {})
    progress = stats.get("progress") or {"stage": run.status, "percent": 100 if run.status in {"completed", "failed", "cancelled"} else 0, "message": run.status}
    options = stats.get("options") or {}
    payload: dict[str, Any] = {
        "id": str(run.id),
        "project_id": str(run.project_id),
        "start_url": run.start_url,
        "base_url": run.base_url,
        "mode": run.mode,
        "trigger": stats.get("trigger", "manual"),
        "status": run.status,
        "stats": stats,
        "warnings": run.warnings or [],
        "error": run.error,
        "discovered_count": run.discovered_count,
        "applied_count": run.applied_count,
        "progress": progress,
        "options": options,
        "created_at": isoformat(run.created_at),
        "started_at": isoformat(run.started_at),
        "finished_at": isoformat(run.finished_at),
    }
    if scope is not None:
        payload["scope"] = scope.public_dict()
    if candidates is not None:
        serialized = [serialize_candidate(item) for item in candidates]
        counts: dict[str, Any] = {
            "by_change": {},
            "by_approval": {},
            "by_confidence": {},
            "needs_auth": 0,
            "soft_404": 0,
        }
        for item in serialized:
            change = item["change_type"]
            approval = item["approval_status"]
            confidence = item["confidence"]
            counts["by_change"][change] = counts["by_change"].get(change, 0) + 1
            counts["by_approval"][approval] = counts["by_approval"].get(approval, 0) + 1
            counts["by_confidence"][confidence] = counts["by_confidence"].get(confidence, 0) + 1
            if item["auth_required"]:
                counts["needs_auth"] += 1
            if item["soft_404"]:
                counts["soft_404"] += 1
        payload["candidate_counts"] = counts
        payload["candidates"] = serialized
    return payload


async def load_candidates(session: AsyncSession, run_id: UUID) -> list[DiscoveryCandidate]:
    rows = (
        await session.execute(
            select(DiscoveryCandidate)
            .where(DiscoveryCandidate.run_id == run_id)
            .order_by(DiscoveryCandidate.path.asc(), DiscoveryCandidate.method.asc())
        )
    ).scalars().all()
    return list(rows)


async def latest_run_for_project(session: AsyncSession, project_id: UUID) -> DiscoveryRun | None:
    return (
        await session.execute(
            select(DiscoveryRun).where(DiscoveryRun.project_id == project_id).order_by(DiscoveryRun.created_at.desc()).limit(1)
        )
    ).scalar_one_or_none()


async def get_run_or_404(session: AsyncSession, run_id: UUID) -> DiscoveryRun:
    run = await session.get(DiscoveryRun, run_id)
    if run is None:
        raise NotFoundError("Discovery run", run_id)
    return run


async def recover_interrupted_discovery_runs(
    session_factory: async_sessionmaker[AsyncSession],
) -> int:
    """Mark runs left queued/running by a previous server process as failed on startup."""
    async with session_factory() as session:
        rows = list(
            (
                await session.execute(
                    select(DiscoveryRun).where(DiscoveryRun.status.in_(["queued", "running"]))
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            return 0
        now = utcnow()
        for run in rows:
            run.status = "failed"
            run.error = "Discovery was interrupted by a server restart"
            run.finished_at = now
            run.stats = {
                **(run.stats or {}),
                "progress": {"stage": "failed", "percent": 100, "message": run.error},
            }
        await session.commit()
        return len(rows)
