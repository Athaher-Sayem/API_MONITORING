from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, Request, Response

from apimon.core.auth import add_audit
from apimon.core.errors import AppError
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.db.enums import Role

router = APIRouter(prefix="/api/v1/system", tags=["system"])


def _sqlite_backup_bytes(source_path: str, temp_dir: Path) -> bytes:
    temp_dir.mkdir(parents=True, exist_ok=True)
    destination_path = temp_dir / f"backup-{uuid4().hex}.db"
    source = sqlite3.connect(source_path)
    destination = sqlite3.connect(str(destination_path))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    try:
        return destination_path.read_bytes()
    finally:
        destination_path.unlink(missing_ok=True)


@router.get("/backup")
async def download_backup(
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db = Depends(get_db),  # type: ignore[assignment]
) -> Response:
    settings = request.app.state.settings
    engine = request.app.state.engine
    url = engine.url if engine is not None else None
    backend = url.get_backend_name() if url is not None else ""
    database = url.database if url is not None else None
    if backend != "sqlite" or not database or database == ":memory:":
        raise AppError(
            "backup_not_supported",
            "Online database download is available for SQLite deployments. For PostgreSQL use pg_dump.",
            status_code=501,
        )
    data = await asyncio.to_thread(_sqlite_backup_bytes, database, settings.data_dir / "tmp")
    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    add_audit(
        db,
        action="system.backup_downloaded",
        user_id=ctx.user.id,
        entity_type="system",
        entity_id="backup",
        ip_address=request.client.host if request.client else None,
        details={"bytes": len(data)},
    )
    await db.commit()
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="apimon-backup-{timestamp}.db"'},
    )
