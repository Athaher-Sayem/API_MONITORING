from __future__ import annotations

import gzip
import json

from fastapi import APIRouter, Depends, Request
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.api_keys import authenticate_api_key
from apimon.core.errors import AppError, AuthError, RateLimitError
from apimon.core.security.sessions import get_db
from apimon.core.time import utcnow
from apimon.ingest.models import BatchPayload
from apimon.ingest.service import process_sdk_batch

router = APIRouter(prefix="/ingest/v1", tags=["ingest"])


def _extract_api_key(request: Request) -> str | None:
    header = request.headers.get("X-API-Key")
    if header:
        return header.strip()
    authorization = request.headers.get("Authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


@router.post("/batch")
async def ingest_batch(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    settings = request.app.state.settings
    raw_key = _extract_api_key(request)
    now = utcnow()
    auth = await authenticate_api_key(db, raw_key, kind="sdk", required_scope="ingest:write", now=now)
    if auth is None:
        raise AuthError("Invalid or revoked project API key", code="invalid_api_key")
    api_key, project = auth
    limiter = getattr(request.app.state, "ingest_limiter", None)
    if limiter is not None and not limiter.check(str(api_key.id)):
        raise RateLimitError("Ingest rate limit exceeded for this project key", retry_after=limiter.retry_after(str(api_key.id)))

    raw_body = await request.body()
    compressed_limit = max(settings.max_ingest_body_bytes * 2, 1_000_000)
    if len(raw_body) > compressed_limit:
        raise AppError("payload_too_large", "Ingest batch exceeds the maximum request size", status_code=413)
    if not raw_body:
        raise AppError("empty_batch", "Ingest batch body is empty", status_code=400)
    encoding = request.headers.get("Content-Encoding", "").lower().strip()
    if encoding == "gzip":
        try:
            body = gzip.decompress(raw_body)
        except Exception as exc:
            raise AppError("invalid_encoding", "Request body is not valid gzip data", status_code=400) from exc
    elif encoding in {"", "identity"}:
        body = raw_body
    else:
        raise AppError("unsupported_encoding", "Only gzip or identity content encoding is supported", status_code=415)
    if len(body) > settings.max_ingest_body_bytes:
        raise AppError("payload_too_large", "Decompressed ingest batch exceeds the maximum size", status_code=413)
    try:
        data = json.loads(body)
    except Exception as exc:
        raise AppError("invalid_json", "Ingest batch must be valid JSON", status_code=400) from exc
    try:
        payload = BatchPayload.model_validate(data)
    except ValidationError as exc:
        details = [
            {"field": ".".join(str(part) for part in error.get("loc", [])), "message": error.get("msg", "Invalid value")}
            for error in exc.errors()[:20]
        ]
        raise AppError("validation_error", "Ingest batch validation failed", status_code=422, details=details) from exc

    result = await process_sdk_batch(db, project, payload, settings, now=now)
    await db.commit()
    return result
