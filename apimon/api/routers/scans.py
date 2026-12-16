from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.errors import NotFoundError
from apimon.core.security.sessions import AuthContext, get_db, require_min_role
from apimon.db.enums import Role
from apimon.db.models import Project, ScanDiff, ScanRun
from apimon.scanner.persistence import approve_diffs, reject_diffs, serialize_diff, serialize_scan

router = APIRouter(prefix="/api/v1/scans", tags=["scans"])


class BulkDecisionRequest(BaseModel):
    diff_ids: list[str] | None = Field(default=None)


async def _load_scan(db: AsyncSession, scan_id: UUID) -> tuple[ScanRun, Project]:
    scan = await db.get(ScanRun, scan_id)
    if scan is None:
        raise NotFoundError("Scan", scan_id)
    project = await db.get(Project, scan.project_id)
    if project is None:
        raise NotFoundError("Project", scan.project_id)
    return scan, project


async def _load_diffs(db: AsyncSession, scan_id: UUID, diff_ids: list[str] | None = None) -> list[ScanDiff]:
    stmt = select(ScanDiff).where(ScanDiff.scan_run_id == scan_id).order_by(ScanDiff.created_at.asc())
    rows = list((await db.execute(stmt)).scalars().all())
    if diff_ids is None:
        return rows
    wanted = set(diff_ids)
    return [row for row in rows if str(row.id) in wanted]


@router.get("/{scan_id}")
async def get_scan(
    scan_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    scan, _ = await _load_scan(db, scan_id)
    diffs = await _load_diffs(db, scan_id)
    return serialize_scan(scan, diffs)


@router.get("/{scan_id}/diffs")
async def list_diffs(
    scan_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.VIEWER)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _load_scan(db, scan_id)
    diffs = await _load_diffs(db, scan_id)
    return {"items": [serialize_diff(d) for d in diffs], "total": len(diffs)}


@router.post("/{scan_id}/diffs/{diff_id}/approve")
async def approve_diff(
    scan_id: UUID,
    diff_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    from apimon.core.licensing import enforce_limit

    scan, project = await _load_scan(db, scan_id)
    diff = (await db.execute(select(ScanDiff).where(ScanDiff.id == diff_id, ScanDiff.scan_run_id == scan_id))).scalar_one_or_none()
    if diff is None:
        raise NotFoundError("Scan diff", diff_id)
    if diff.status == "pending" and diff.change_type == "added":
        await enforce_limit(db, request.app.state.settings, "endpoints", additional=1)
    await approve_diffs(db, project, [diff])
    await db.commit()
    return serialize_diff(diff)


@router.post("/{scan_id}/diffs/{diff_id}/reject")
async def reject_diff(
    scan_id: UUID,
    diff_id: UUID,
    _ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _load_scan(db, scan_id)
    diff = (await db.execute(select(ScanDiff).where(ScanDiff.id == diff_id, ScanDiff.scan_run_id == scan_id))).scalar_one_or_none()
    if diff is None:
        raise NotFoundError("Scan diff", diff_id)
    await reject_diffs(db, [diff])
    await db.commit()
    return serialize_diff(diff)


@router.post("/{scan_id}/approve")
async def approve_scan_diffs(
    scan_id: UUID,
    payload: BulkDecisionRequest,
    request: Request,
    _ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    from apimon.core.licensing import enforce_limit

    _, project = await _load_scan(db, scan_id)
    diffs = await _load_diffs(db, scan_id, payload.diff_ids)
    additions = sum(1 for diff in diffs if diff.status == "pending" and diff.change_type == "added")
    if additions:
        await enforce_limit(db, request.app.state.settings, "endpoints", additional=additions)
    counts = await approve_diffs(db, project, diffs)
    await db.commit()
    return {**counts, "items": [serialize_diff(d) for d in diffs]}


@router.post("/{scan_id}/reject")
async def reject_scan_diffs(
    scan_id: UUID,
    payload: BulkDecisionRequest,
    _ctx: AuthContext = Depends(require_min_role(Role.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _load_scan(db, scan_id)
    diffs = await _load_diffs(db, scan_id, payload.diff_ids)
    counts = await reject_diffs(db, diffs)
    await db.commit()
    return {**counts, "items": [serialize_diff(d) for d in diffs]}
