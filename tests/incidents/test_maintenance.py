from datetime import UTC, datetime
from uuid import uuid4

from apimon.db.models import Endpoint, MaintenanceWindow
from apimon.incidents.maintenance import endpoint_in_scope, maintenance_active_at


def window(start, end, recurrence="none", scope_type="project", scope_id=None):
    return MaintenanceWindow(
        project_id=uuid4(),
        name="Window",
        starts_at=start,
        ends_at=end,
        recurrence=recurrence,
        timezone="UTC",
        scope_type=scope_type,
        scope_id=scope_id,
        suppress_alerts=True,
    )


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def test_one_off_window_bounds():
    w = window(utc(2026, 12, 16, 10, 0), utc(2026, 12, 16, 11, 0))
    assert maintenance_active_at(w, utc(2026, 12, 16, 10, 30))
    assert not maintenance_active_at(w, utc(2026, 12, 16, 9, 59))
    assert not maintenance_active_at(w, utc(2026, 12, 16, 11, 1))


def test_daily_recurring_window():
    w = window(utc(2026, 12, 10, 2, 0), utc(2026, 12, 10, 3, 0), recurrence="daily")
    assert maintenance_active_at(w, utc(2026, 12, 16, 2, 30))
    assert not maintenance_active_at(w, utc(2026, 12, 16, 3, 30))
    assert not maintenance_active_at(w, utc(2026, 12, 9, 2, 30))


def test_weekly_recurring_window():
    start = utc(2026, 12, 2, 4, 0)  # Wednesday
    w = window(start, utc(2026, 12, 2, 5, 0), recurrence="weekly")
    assert maintenance_active_at(w, utc(2026, 12, 16, 4, 30))  # Wednesday two weeks later
    assert not maintenance_active_at(w, utc(2026, 12, 17, 4, 30))


def test_monthly_recurring_window_clamps_short_months():
    start = utc(2026, 1, 31, 2, 0)
    w = window(start, utc(2026, 1, 31, 3, 0), recurrence="monthly")
    assert maintenance_active_at(w, utc(2026, 2, 28, 2, 30))
    assert maintenance_active_at(w, utc(2026, 3, 31, 2, 30))
    assert not maintenance_active_at(w, utc(2026, 2, 27, 2, 30))


def test_scope_matching():
    project_id, service_id, group_id, endpoint_id = uuid4(), uuid4(), uuid4(), uuid4()
    endpoint = Endpoint(
        id=endpoint_id,
        project_id=project_id,
        service_id=service_id,
        group_id=group_id,
        method="GET",
        path="/x",
        confidence="high",
    )
    assert endpoint_in_scope(window(utc(2026, 1, 1), utc(2026, 1, 2), scope_type="project", scope_id=project_id), endpoint)
    assert endpoint_in_scope(window(utc(2026, 1, 1), utc(2026, 1, 2), scope_type="service", scope_id=service_id), endpoint)
    assert endpoint_in_scope(window(utc(2026, 1, 1), utc(2026, 1, 2), scope_type="group", scope_id=group_id), endpoint)
    assert endpoint_in_scope(window(utc(2026, 1, 1), utc(2026, 1, 2), scope_type="endpoint", scope_id=endpoint_id), endpoint)
    assert not endpoint_in_scope(window(utc(2026, 1, 1), utc(2026, 1, 2), scope_type="service", scope_id=uuid4()), endpoint)
    assert not endpoint_in_scope(window(utc(2026, 1, 1), utc(2026, 1, 2), scope_type="endpoint", scope_id=None), endpoint)
