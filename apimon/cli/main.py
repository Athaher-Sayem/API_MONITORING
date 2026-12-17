from __future__ import annotations

import asyncio
import os
import socket
import sys
from datetime import UTC
from pathlib import Path

import typer

from apimon import __version__
from apimon.core.branding import PRODUCT_NAME
from apimon.core.config import Settings, get_settings

app = typer.Typer(
    name="apimon",
    help=f"{PRODUCT_NAME} — self-hosted API monitoring platform.",
    no_args_is_help=True,
    add_completion=False,
)


def _resolve_settings(data_dir: Path | None, **overrides) -> Settings:  # type: ignore[no-untyped-def]
    base = get_settings()
    updates: dict = dict(overrides)
    if data_dir is not None:
        updates["data_dir"] = data_dir
    return base.model_copy(update=updates) if updates else base


def _port_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


@app.command()
def version() -> None:
    """Print the APIMon version."""
    typer.echo(f"{PRODUCT_NAME} {__version__}")


@app.command()
def start(
    host: str = typer.Option(None, "--host", help="Bind address (default from APIMON_HOST)."),
    port: int = typer.Option(None, "--port", help="Bind port (default from APIMON_PORT)."),
    data_dir: Path | None = typer.Option(None, "--data-dir", help="Data directory."),
    no_browser: bool = typer.Option(False, "--no-browser", help="Do not open the dashboard URL."),
) -> None:
    """Start the APIMon server, scheduler and alert workers."""
    import uvicorn

    overrides: dict = {}
    if host:
        overrides["host"] = host
    if port:
        overrides["port"] = port
    get_settings.cache_clear()
    settings = _resolve_settings(data_dir, **overrides)
    if "base_url" not in settings.model_fields_set and ("host" in overrides or "port" in overrides):
        public_host = settings.host
        if public_host in {"0.0.0.0", "::", ""}:
            public_host = "127.0.0.1"
        elif ":" in public_host and not public_host.startswith("["):
            public_host = f"[{public_host}]"
        settings = settings.model_copy(update={"base_url": f"http://{public_host}:{settings.port}"})
    settings.ensure_dirs()
    # uvicorn imports the module-level app, so export resolved settings through env.
    os.environ["APIMON_DATA_DIR"] = str(settings.data_dir.resolve())
    os.environ["APIMON_HOST"] = settings.host
    os.environ["APIMON_PORT"] = str(settings.port)
    os.environ["APIMON_BASE_URL"] = settings.base_url
    # Drop the cached Settings from _resolve_settings so the module-level app imported by
    # Uvicorn picks up the exported environment overrides (especially --data-dir).
    get_settings.cache_clear()
    url = f"http://{settings.host}:{settings.port}"
    typer.echo(f"{PRODUCT_NAME} starting")
    typer.echo(f"Dashboard:  {url}")
    typer.echo(f"API docs:   {url}/api/docs")
    typer.echo(f"Data dir:   {settings.data_dir.resolve()}")
    uvicorn.run(
        "apimon.main:app",
        host=settings.host,
        port=settings.port,
        workers=1,
        log_level=settings.log_level.lower(),
        access_log=False,
    )


def _derive_name(source: str) -> str:
    cleaned = source.rstrip("/\\").replace("\\", "/")
    if "github.com/" in cleaned:
        parts = [p for p in cleaned.split("github.com/", 1)[1].split("/") if p]
        if len(parts) >= 2:
            return parts[1].removesuffix(".git")
    name = cleaned.rsplit("/", 1)[-1].removesuffix(".git").removesuffix(".zip")
    return name or "Untitled API"


def _print_scan_summary(project_name: str, scan, diffs, base_url: str | None) -> None:  # type: ignore[no-untyped-def]
    stats = scan.stats or {}
    confidence = stats.get("confidence", {})
    stack = stats.get("stack", [])
    pending = [d for d in diffs if d.status == "pending"]
    typer.echo("")
    typer.echo(f"Project:             {project_name}")
    typer.echo(f"Stack detected:      {', '.join(stack) if stack else 'not recognized'}")
    typer.echo(f"Endpoints discovered: {scan.endpoint_count}")
    typer.echo(
        "Confidence:          "
        f"{confidence.get('high', 0)} high, {confidence.get('medium', 0)} medium, {confidence.get('low', 0)} low"
    )
    typer.echo(f"Pending changes:     {len(pending)}")
    if base_url:
        typer.echo(f"Base URL:            {base_url}")
    for warning in (scan.warnings or [])[:5]:
        typer.echo(f"Warning:             {warning}")
    if pending:
        typer.echo("Review the new, changed and removed endpoints in the dashboard before applying them.")
    typer.echo("")
    typer.echo("Next: run `apimon start` and open the dashboard URL to create your admin account.")


@app.command()
def init(
    source: str = typer.Argument(..., help="GitHub repository URL, local folder, or ZIP archive."),
    name: str | None = typer.Option(None, "--name", help="Project name."),
    base_url: str | None = typer.Option(None, "--base-url", help="Running API base URL, e.g. https://api.acme.com."),
    branch: str | None = typer.Option(None, "--branch", help="Git branch or tag to scan."),
    token: str | None = typer.Option(None, "--token", envvar="GITHUB_TOKEN", help="GitHub personal access token."),
    auth_type: str = typer.Option("none", "--auth-type", help="none, bearer, api_key, or basic."),
    bearer_token: str | None = typer.Option(None, "--bearer-token", help="Bearer token for active checks."),
    api_key: str | None = typer.Option(None, "--api-key", help="API key value for active checks."),
    api_key_header: str = typer.Option("X-API-Key", "--api-key-header", help="Header name for API key auth."),
    basic_username: str | None = typer.Option(None, "--basic-username", help="Basic auth username."),
    basic_password: str | None = typer.Option(None, "--basic-password", help="Basic auth password."),
    data_dir: Path | None = typer.Option(None, "--data-dir", help="Data directory."),
    non_interactive: bool = typer.Option(False, "--non-interactive", "--yes", "-y", help="Do not prompt."),
) -> None:
    """Create a project, scan the source and build the API catalog."""
    import asyncio

    from apimon.core.errors import AppError
    from apimon.scanner.service import perform_project_scan

    settings = _resolve_settings(data_dir)
    settings.ensure_dirs()

    async def _run() -> tuple[str, object, list, str | None]:
        from sqlalchemy import select

        from apimon.core.project_auth import validate_and_encrypt_auth
        from apimon.core.security.crypto import SecretBox
        from apimon.core.security.tokens import generate_token
        from apimon.db.engine import create_engine_and_session, init_db
        from apimon.db.models import Project
        from apimon.scanner.service import sanitize_source_ref

        engine, session_factory = create_engine_and_session(settings)
        await init_db(engine)
        box = SecretBox.from_settings(settings)
        try:
            async with session_factory() as session:
                existing = (
                    await session.execute(
                        select(Project).where(Project.repo_url == source, Project.deleted_at.is_(None))
                    )
                ).scalar_one_or_none()
                auth_config = None
                if auth_type == "bearer":
                    auth_config = {"token": bearer_token}
                elif auth_type == "api_key":
                    auth_config = {"name": api_key_header, "value": api_key}
                elif auth_type == "basic":
                    auth_config = {"username": basic_username, "password": basic_password}
                if existing is not None:
                    project = existing
                    if base_url:
                        project.base_url = base_url.rstrip("/")
                else:
                    project = Project(
                        name=(name or _derive_name(source)).strip() or "Untitled API",
                        repo_url=source if source.startswith(("http://", "https://")) else sanitize_source_ref(str(Path(source).resolve())),
                        repo_provider="github" if source.startswith("https://github.com/") else None,
                        default_branch=(branch or "").strip() or None,
                        base_url=base_url.rstrip("/") if base_url else None,
                        auth_type=auth_type,
                        auth_config_encrypted=validate_and_encrypt_auth(box, auth_type, auth_config) if auth_config else None,
                        github_token_encrypted=box.encrypt(token) if token else None,
                        webhook_secret_encrypted=box.encrypt(generate_token(24)),
                    )
                    session.add(project)
                    await session.flush()
                # Local folders are re-scanned from the explicit source argument.
                scan, diffs = await perform_project_scan(
                    session,
                    project,
                    settings,
                    source_ref=source,
                    branch=branch,
                    github_token=token,
                    secret_box=box,
                    display_source=sanitize_source_ref(source),
                )
                return project.name, scan, diffs, project.base_url
        finally:
            await engine.dispose()

    try:
        project_name, scan, diffs, resolved_base_url = asyncio.run(_run())
    except AppError as exc:
        typer.echo(f"Scan failed: {exc.message}", err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        typer.echo(f"Scan failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if not non_interactive and base_url is None and sys.stdin.isatty():
        default_url = resolved_base_url or "http://localhost:8000"
        answer = typer.prompt("Base URL of the running API", default=default_url)
        if answer and answer != resolved_base_url:
            async def _update_base() -> None:
                from sqlalchemy import select

                from apimon.db.engine import create_engine_and_session
                from apimon.db.models import Project

                engine, session_factory = create_engine_and_session(settings)
                try:
                    async with session_factory() as session:
                        row = (
                            await session.execute(
                                select(Project).where(Project.name == project_name, Project.deleted_at.is_(None))
                            )
                        ).scalars().first()
                        if row is not None:
                            row.base_url = answer.rstrip("/")
                            await session.commit()
                finally:
                    await engine.dispose()

            asyncio.run(_update_base())
            resolved_base_url = answer.rstrip("/")
    _print_scan_summary(project_name, scan, diffs, resolved_base_url)


@app.command()
def scan(
    project: str | None = typer.Argument(None, help="Project ID to re-scan (optional when only one project exists)."),
    url: str | None = typer.Option(None, "--url", help="GitHub URL or local source to scan."),
    branch: str | None = typer.Option(None, "--branch", help="Git branch or tag."),
    token: str | None = typer.Option(None, "--token", envvar="GITHUB_TOKEN", help="GitHub access token."),
    data_dir: Path | None = typer.Option(None, "--data-dir", help="Data directory."),
    non_interactive: bool = typer.Option(False, "--non-interactive", "--yes", "-y", help="Do not prompt."),
) -> None:
    """Re-scan a project and show pending catalog changes."""
    import asyncio
    from uuid import UUID

    from apimon.core.errors import AppError
    from apimon.scanner.service import perform_project_scan

    _ = non_interactive
    settings = _resolve_settings(data_dir)

    async def _run() -> tuple[str, object, list, str | None]:
        from sqlalchemy import select

        from apimon.core.security.crypto import SecretBox
        from apimon.db.engine import create_engine_and_session, init_db
        from apimon.db.models import Project

        engine, session_factory = create_engine_and_session(settings)
        await init_db(engine)
        box = SecretBox.from_settings(settings)
        try:
            async with session_factory() as session:
                row: Project | None = None
                if project:
                    try:
                        project_uuid = UUID(project)
                    except ValueError:
                        rows = (
                            await session.execute(
                                select(Project).where(Project.name == project, Project.deleted_at.is_(None))
                            )
                        ).scalars().all()
                    else:
                        rows = [p for p in [await session.get(Project, project_uuid)] if p is not None and p.deleted_at is None]
                    if len(rows) != 1:
                        raise AppError("project_not_found", "No unique project matched that ID or name", status_code=404)
                    row = rows[0]
                else:
                    rows = list(
                        (await session.execute(select(Project).where(Project.deleted_at.is_(None)))).scalars().all()
                    )
                    if not rows:
                        raise AppError("no_project", "No project found. Run `apimon init <source>` first.", status_code=404)
                    if len(rows) > 1:
                        raise AppError("multiple_projects", "Multiple projects exist. Pass a project ID or name.", status_code=400)
                    row = rows[0]
                source_ref = url or row.repo_url
                if not source_ref:
                    raise AppError("missing_source", "Project has no repository URL. Pass --url.", status_code=400)
                scan_run, diffs = await perform_project_scan(
                    session,
                    row,
                    settings,
                    source_ref=source_ref,
                    branch=branch,
                    github_token=token,
                    secret_box=box,
                )
                return row.name, scan_run, diffs, row.base_url
        finally:
            await engine.dispose()

    try:
        project_name, scan_run, diffs, resolved_base_url = asyncio.run(_run())
    except AppError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        typer.echo(f"Scan failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    _print_scan_summary(project_name, scan_run, diffs, resolved_base_url)


@app.command()
def demo(
    port: int = typer.Option(8090, "--port", help="Local port for the demo server."),
    data_dir: Path | None = typer.Option(None, "--data-dir", help="Demo data directory (defaults to ~/.apimon/demo)."),
    reset: bool = typer.Option(False, "--reset", help="Delete and recreate the demo dataset."),
    no_browser: bool = typer.Option(False, "--no-browser", help="Do not open the browser automatically."),
) -> None:
    """Launch APIMon with a rich demo dataset and live simulated traffic."""
    import shutil
    import threading
    import webbrowser

    import uvicorn

    demo_dir = (data_dir or (Path.home() / ".apimon" / "demo")).resolve()
    if reset and demo_dir.exists():
        shutil.rmtree(demo_dir)
    demo_dir.mkdir(parents=True, exist_ok=True)
    os.environ["APIMON_DATA_DIR"] = str(demo_dir)
    os.environ["APIMON_DEMO_MODE"] = "1"
    os.environ["APIMON_ENABLE_BACKGROUND"] = "1"
    os.environ["APIMON_HOST"] = "127.0.0.1"
    os.environ["APIMON_PORT"] = str(port)
    os.environ["APIMON_BASE_URL"] = f"http://127.0.0.1:{port}"
    url = f"http://127.0.0.1:{port}"
    typer.echo(f"{PRODUCT_NAME} demo workspace")
    typer.echo(f"Dashboard:  {url}  (auto-signs in as Demo Owner)")
    typer.echo(f"Data dir:   {demo_dir}")
    typer.echo("Local demo only — the demo login is enabled while this server runs. Do not expose it to the internet.")
    if not no_browser:
        threading.Timer(2.0, lambda: webbrowser.open(url)).start()
    uvicorn.run("apimon.main:app", host="127.0.0.1", port=port, workers=1, log_level="warning", access_log=False)


@app.command()
def status(data_dir: Path | None = typer.Option(None, "--data-dir", help="Data directory.")) -> None:
    """Show whether the local APIMon instance is initialized."""
    settings = _resolve_settings(data_dir)
    db_path = settings.data_dir / "apimon.db"
    if settings.is_sqlite and not db_path.exists():
        typer.echo("APIMon data directory exists but the database is not initialized yet.")
        typer.echo(f"Data dir: {settings.data_dir.resolve()}")
        raise typer.Exit(code=0)

    async def _inspect() -> tuple[int, int, int]:
        from sqlalchemy import func, select

        from apimon.db.engine import create_engine_and_session
        from apimon.db.models import Endpoint, Project, User

        engine, session_factory = create_engine_and_session(settings)
        try:
            async with session_factory() as session:
                users = int((await session.execute(select(func.count()).select_from(User))).scalar_one())
                projects = int(
                    (await session.execute(select(func.count()).select_from(Project).where(Project.deleted_at.is_(None)))).scalar_one()
                )
                endpoints = int(
                    (await session.execute(select(func.count()).select_from(Endpoint).where(Endpoint.deleted_at.is_(None)))).scalar_one()
                )
            return users, projects, endpoints
        finally:
            await engine.dispose()

    try:
        users, projects, endpoints = asyncio.run(_inspect())
    except Exception as exc:
        typer.echo(f"Database is not ready: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"{PRODUCT_NAME} status")
    typer.echo(f"Database:   {settings.sqlalchemy_url.split('@')[-1]}")
    typer.echo(f"Users:      {users}")
    typer.echo(f"Projects:   {projects}")
    typer.echo(f"Endpoints:  {endpoints}")
    typer.echo(f"Dashboard:  {settings.base_url}")


@app.command()
def doctor(data_dir: Path | None = typer.Option(None, "--data-dir", help="Data directory.")) -> None:
    """Check Python, data directory, database and port readiness."""

    async def _check_db(settings: Settings) -> tuple[bool, str]:
        from sqlalchemy import text

        from apimon.db.engine import create_engine_and_session, init_db

        try:
            engine, _ = create_engine_and_session(settings)
            await init_db(engine)
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            await engine.dispose()
            return True, "database reachable"
        except Exception as exc:
            return False, f"database error: {exc}"

    settings = _resolve_settings(data_dir)
    checks: list[tuple[str, bool, str]] = []
    checks.append(("Python", sys.version_info >= (3, 11), sys.version.split()[0]))
    try:
        settings.ensure_dirs()
        probe = settings.data_dir / ".apimon-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        checks.append(("Data directory", True, str(settings.data_dir.resolve())))
    except Exception as exc:
        checks.append(("Data directory", False, str(exc)))
    try:
        if settings.is_sqlite:
            db_ok, db_detail = asyncio.run(_check_db(settings))
        else:
            from apimon.db.engine import check_db, create_engine_and_session

            engine, _ = create_engine_and_session(settings)
            db_ok = asyncio.run(check_db(engine))
            asyncio.run(engine.dispose())
            db_detail = "database reachable" if db_ok else "database unavailable"
        checks.append(("Database", db_ok, db_detail))
    except Exception as exc:
        checks.append(("Database", False, str(exc)))
    port_ok = _port_available(settings.host, settings.port)
    checks.append(("Port", port_ok, f"{settings.host}:{settings.port} " + ("available" if port_ok else "in use")))
    typer.echo(f"{PRODUCT_NAME} doctor")
    failed = False
    for name, ok, detail in checks:
        typer.echo(f"[{'ok' if ok else 'FAIL'}] {name}: {detail}")
        failed = failed or (not ok and name in {"Python", "Data directory", "Database"})
    if failed:
        raise typer.Exit(code=1)


@app.command()
def backup(
    output: Path | None = typer.Option(None, "--output", "-o", help="Backup file path (default: <data-dir>/backups/apimon-YYYYMMDD-HHMMSS.db)."),
    data_dir: Path | None = typer.Option(None, "--data-dir", help="Data directory."),
) -> None:
    """Create a consistent online backup of the SQLite database."""
    import sqlite3
    from datetime import datetime

    from apimon.core.errors import AppError
    from apimon.core.licensing import get_license_info
    from apimon.db.engine import create_engine_and_session, init_db

    settings = _resolve_settings(data_dir)
    settings.ensure_dirs()

    async def _prepare():  # type: ignore[no-untyped-def]
        engine, session_factory = create_engine_and_session(settings)
        if engine.url.get_backend_name() != "sqlite":
            await engine.dispose()
            raise AppError("backup_not_supported", "Backup is available for SQLite databases. For PostgreSQL use pg_dump.", status_code=400)
        await init_db(engine)
        database_path = str(engine.url.database)
        async with session_factory() as session:
            info = await get_license_info(session, settings)
            await session.commit()
        await engine.dispose()
        return database_path, info

    try:
        db_path, _info = asyncio.run(_prepare())
    except AppError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(code=1) from exc
    destination = output or (settings.data_dir / "backups" / f"apimon-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}.db")
    destination = destination.expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(db_path)
    target = sqlite3.connect(str(destination))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    size_kb = destination.stat().st_size / 1024.0
    typer.echo(f"Backup written to {destination} ({size_kb:.1f} KB)")
    typer.echo("Store backups securely: they contain encrypted secrets and monitoring history.")


@app.command("export")
def export_command(
    project_ref: str | None = typer.Argument(None, help="Project name or ID (optional when only one project exists)."),
    output: Path | None = typer.Option(None, "--output", "-o", help="Output file path."),
    fmt: str = typer.Option("json", "--format", "-f", help="Export format: json or csv."),
    data_dir: Path | None = typer.Option(None, "--data-dir", help="Data directory."),
) -> None:
    """Export the API catalog (no secrets) as JSON or CSV."""
    import csv
    import io
    import json
    from uuid import UUID

    from sqlalchemy import select

    from apimon.core.errors import AppError
    from apimon.core.time import isoformat, utcnow
    from apimon.db.engine import create_engine_and_session, init_db
    from apimon.db.models import Endpoint, EndpointConfig, Group, Project, Service

    fmt = fmt.lower().strip()
    if fmt not in {"json", "csv"}:
        typer.echo("Format must be 'json' or 'csv'", err=True)
        raise typer.Exit(code=1)
    settings = _resolve_settings(data_dir)

    async def _collect() -> tuple[dict, list[dict]]:
        engine, session_factory = create_engine_and_session(settings)
        await init_db(engine)
        try:
            async with session_factory() as session:
                row: Project | None = None
                if project_ref:
                    rows: list[Project] = []
                    try:
                        identifier = UUID(project_ref)
                    except ValueError:
                        rows = list((await session.execute(select(Project).where(Project.name == project_ref, Project.deleted_at.is_(None)))).scalars().all())
                    else:
                        candidate = await session.get(Project, identifier)
                        if candidate is not None and candidate.deleted_at is None:
                            rows = [candidate]
                    if len(rows) != 1:
                        raise AppError("project_not_found", "No unique project matched that ID or name", status_code=404)
                    row = rows[0]
                else:
                    rows = list((await session.execute(select(Project).where(Project.deleted_at.is_(None)))).scalars().all())
                    if not rows:
                        raise AppError("no_project", "No project found to export", status_code=404)
                    if len(rows) > 1:
                        raise AppError("multiple_projects", "Multiple projects exist. Pass a project name or ID.", status_code=400)
                    row = rows[0]
                endpoint_rows = (
                    await session.execute(
                        select(Endpoint, EndpointConfig, Service.name, Group.name)
                        .join(EndpointConfig, EndpointConfig.endpoint_id == Endpoint.id, isouter=True)
                        .join(Service, Service.id == Endpoint.service_id, isouter=True)
                        .join(Group, Group.id == Endpoint.group_id, isouter=True)
                        .where(Endpoint.project_id == row.id, Endpoint.deleted_at.is_(None))
                        .order_by(Endpoint.path.asc(), Endpoint.method.asc())
                    )
                ).all()
                items = []
                for endpoint, config, service_name, group_name in endpoint_rows:
                    items.append(
                        {
                            "id": str(endpoint.id),
                            "method": endpoint.method,
                            "path": endpoint.path,
                            "name": endpoint.name,
                            "description": endpoint.description,
                            "service": service_name,
                            "group": group_name,
                            "framework": endpoint.framework,
                            "confidence": endpoint.confidence,
                            "source_origin": endpoint.source_origin,
                            "is_manual": endpoint.is_manual,
                            "is_paused": config.is_paused if config else endpoint.method not in {"GET", "HEAD"},
                            "interval_s": config.interval_s if config else None,
                            "timeout_s": config.timeout_s if config else None,
                            "expected_status": config.expected_status if config else None,
                            "assertions": config.assertions if config else [],
                            "max_latency_ms": config.max_latency_ms if config else None,
                            "follow_redirects": config.follow_redirects if config else False,
                            "related_tables": endpoint.related_tables,
                            "parameters": endpoint.parameters,
                        }
                    )
                project_data = {
                    "name": row.name,
                    "repo_url": row.repo_url,
                    "base_url": row.base_url,
                    "default_branch": row.default_branch,
                    "exported_at": isoformat(utcnow()),
                }
                return project_data, items
        finally:
            await engine.dispose()

    try:
        project_data, items = asyncio.run(_collect())
    except AppError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(code=1) from exc
    safe_name = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in project_data["name"]).strip("-") or "project"
    destination = output or Path(f"apimon-export-{safe_name}.{fmt}")
    destination = destination.expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "json":
        destination.write_text(json.dumps({"project": project_data, "endpoints": items}, indent=2, default=str), encoding="utf-8")
    else:
        buffer = io.StringIO(newline="")
        fieldnames = ["method", "path", "name", "service", "group", "framework", "confidence", "source_origin", "is_paused", "interval_s", "timeout_s", "expected_status", "max_latency_ms"]
        writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for item in items:
            row = dict(item)
            row["expected_status"] = ",".join(str(code) for code in (item.get("expected_status") or []))
            writer.writerow(row)
        destination.write_text(buffer.getvalue(), encoding="utf-8")
    typer.echo(f"Exported {len(items)} endpoint(s) to {destination}")


license_app = typer.Typer(help="Manage offline license keys.")
app.add_typer(license_app, name="license")


@license_app.command("install")
def license_install(
    key: str = typer.Argument(..., help="Signed license key string."),
    data_dir: Path | None = typer.Option(None, "--data-dir", help="Data directory."),
) -> None:
    """Install and verify a signed license key offline."""
    from apimon.core.errors import AppError
    from apimon.core.licensing import install_license_key
    from apimon.core.security.crypto import SecretBox
    from apimon.db.engine import create_engine_and_session, init_db

    settings = _resolve_settings(data_dir)
    settings.ensure_dirs()

    async def _install():  # type: ignore[no-untyped-def]
        engine, session_factory = create_engine_and_session(settings)
        await init_db(engine)
        try:
            async with session_factory() as session:
                box = SecretBox.from_settings(settings)
                info = await install_license_key(session, settings, key, box)
                await session.commit()
                return info
        finally:
            await engine.dispose()

    try:
        info = asyncio.run(_install())
    except AppError as exc:
        typer.echo(f"License was not installed: {exc.message}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo("License installed successfully.")
    typer.echo(f"Plan:     {info.plan}")
    typer.echo(f"Customer: {info.customer_name or '—'}")
    limits = info.limits
    projects_label = "unlimited" if limits["max_projects"] < 0 else str(limits["max_projects"])
    endpoints_label = "unlimited" if limits["max_endpoints"] < 0 else str(limits["max_endpoints"])
    sdk_apps_label = "unlimited" if limits["max_sdk_apps"] < 0 else str(limits["max_sdk_apps"])
    typer.echo(
        f"Limits:   projects={projects_label}, endpoints={endpoints_label}, sdk_apps={sdk_apps_label}, retention_days={limits['retention_days']}"
    )
