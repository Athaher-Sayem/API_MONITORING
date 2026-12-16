from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from apimon import __version__

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@router.get("/readyz")
async def readyz(request: Request):  # type: ignore[no-untyped-def]
    engine = getattr(request.app.state, "engine", None)
    if engine is None:
        return JSONResponse({"status": "not_ready", "reason": "database not initialized"}, status_code=503)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse({"status": "not_ready", "reason": "database unavailable"}, status_code=503)
    return {"status": "ready", "version": __version__}
