from __future__ import annotations

from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.errors import NotFoundError
from apimon.core.time import utcnow
from apimon.db.models import Project, Setting

T = TypeVar("T")


class ProjectRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, *, name: str, repo_url: str | None = None, **kwargs: Any) -> Project:
        project = Project(name=name, repo_url=repo_url, **kwargs)
        self.session.add(project)
        await self.session.flush()
        return project

    async def get(self, project_id: UUID, *, include_deleted: bool = False) -> Project | None:
        stmt = select(Project).where(Project.id == project_id)
        if not include_deleted:
            stmt = stmt.where(Project.deleted_at.is_(None))
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def require(self, project_id: UUID) -> Project:
        project = await self.get(project_id)
        if project is None:
            raise NotFoundError("Project", project_id)
        return project

    async def list(self, *, limit: int = 100, offset: int = 0) -> list[Project]:
        stmt = (
            select(Project)
            .where(Project.deleted_at.is_(None))
            .order_by(Project.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def count(self) -> int:
        stmt = select(func.count()).select_from(Project).where(Project.deleted_at.is_(None))
        return int((await self.session.execute(stmt)).scalar_one())

    async def update(self, project: Project, **values: Any) -> Project:
        for key, value in values.items():
            if hasattr(project, key):
                setattr(project, key, value)
        project.updated_at = utcnow()
        await self.session.flush()
        return project

    async def soft_delete(self, project_id: UUID) -> None:
        project = await self.get(project_id)
        if project is None:
            raise NotFoundError("Project", project_id)
        project.deleted_at = utcnow()
        await self.session.flush()


class SettingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, key: str, default: Any = None) -> Any:
        row = await self.session.get(Setting, key)
        return row.value if row is not None else default

    async def set(self, key: str, value: Any) -> Setting:
        row = await self.session.get(Setting, key)
        if row is None:
            row = Setting(key=key, value=value)
            self.session.add(row)
        else:
            row.value = value
            row.updated_at = utcnow()
        await self.session.flush()
        return row
