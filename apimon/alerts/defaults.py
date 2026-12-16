from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from apimon.db.models import AlertRule, Project


async def create_default_rules(session: AsyncSession, project: Project) -> list[AlertRule]:
    """Every project starts with sane down/recovered rules.

    Rules with an empty channel_ids list deliver to all enabled channels in the project,
    so connecting the first channel immediately makes default alerts work.
    """
    rules = [
        AlertRule(
            project_id=project.id,
            name="Endpoint is down",
            rule_type="down",
            severity="critical",
            scope_type="project",
            params={
                "consecutive_failures": 2,
                "consecutive_successes": 2,
                "cooldown_minutes": 15,
                "escalate_after_minutes": 0,
            },
            channel_ids=[],
            is_enabled=True,
        ),
        AlertRule(
            project_id=project.id,
            name="Endpoint recovered",
            rule_type="recovered",
            severity="info",
            scope_type="project",
            params={"cooldown_minutes": 1},
            channel_ids=[],
            is_enabled=True,
        ),
    ]
    session.add_all(rules)
    await session.flush()
    return rules
