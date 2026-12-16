from __future__ import annotations

import asyncio
import os
import socket
import sys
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
    settings = _resolve_settings(data_dir, **overrides)
    settings.ensure_dirs()
    # uvicorn imports the module-level app, so export resolved settings through env.
    os.environ["APIMON_DATA_DIR"] = str(settings.data_dir.resolve())
    os.environ["APIMON_HOST"] = settings.host
    os.environ["APIMON_PORT"] = str(settings.port)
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
