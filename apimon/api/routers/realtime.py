from __future__ import annotations

import asyncio
import json
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from apimon.core.security.sessions import AuthContext, require_min_role
from apimon.db.enums import Role

router = APIRouter(prefix="/api/v1", tags=["realtime"])


@router.get("/events")
async def event_stream(
    request: Request,
    project_id: UUID | None = Query(default=None),
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
) -> StreamingResponse:
    runtime = getattr(request.app.state, "runtime", None)
    bus = getattr(runtime, "event_bus", None) if runtime is not None else None

    async def generator():  # type: ignore[no-untyped-def]
        if bus is None:
            yield "event: connected\ndata: {\"type\":\"connected\"}\n\n"
            try:
                while True:
                    await asyncio.sleep(15)
                    yield ": heartbeat\n\n"
            except asyncio.CancelledError:
                return
        async with bus.subscribe() as queue:
            yield "event: connected\ndata: {\"type\":\"connected\"}\n\n"
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                    except TimeoutError:
                        yield ": heartbeat\n\n"
                        continue
                    if project_id is not None and event.get("project_id") not in (None, str(project_id)):
                        continue
                    yield f"data: {json.dumps(event, default=str)}\n\n"
            except asyncio.CancelledError:
                return

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )
