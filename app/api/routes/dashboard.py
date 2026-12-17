"""
Dashboard numbers. Every query reads dbo.vw_complaint_list (the same view as /api/complaints) and applies the
same area limit, so each number equals the rows the matching Grievances link lists.

GET /api/dashboard/summary        KPI strip: open, overdue, new today, resolved this week, unseen alerts
GET /api/dashboard/needs-action   open complaints that are overdue, due within 24 h, or Critical/High priority

No citizen name, mobile or address is ever returned here.
"""

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends

from app.api.routes.alerts import count_alerts
from app.api.routes.complaints import IST, RESOLVED_ON, RESOLVED_STATUSES, _utc
from app.core.auth import CurrentUser, require
from app.core.db import query, query_one

router = APIRouter(prefix='/dashboard', tags=['dashboard'])

URGENT_PRIORITIES = "('CRITICAL', 'HIGH')"
DUE_SOON_HOURS = 24


def area_clause(user: CurrentUser) -> tuple[str, list]:
    """Field staff: only complaints in their area (same rule as /api/complaints)."""
    if not user.geo_scope:
        return '', []
    return ' AND geo_code IN (SELECT code FROM dbo.fn_geo_descendants(?))', [user.geo_scope]


def india_today():
    return datetime.now(IST).date()


@router.get('/summary')
def summary(user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    today = india_today()
    week_start = today - timedelta(days=today.weekday())  # Monday
    area, params = area_clause(user)
    start_of = lambda d: _utc(datetime(d.year, d.month, d.day))  # noqa: E731 (India midnight in UTC)
    totals = query_one(
        f"""SELECT COUNT(*) AS totalComplaints,
                   SUM(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) AS openComplaints,
                   SUM(CASE WHEN is_overdue = 1 THEN 1 ELSE 0 END) AS overdueComplaints,
                   SUM(CASE WHEN received_at >= ? THEN 1 ELSE 0 END) AS newToday,
                   SUM(CASE WHEN status_code IN {RESOLVED_STATUSES} AND {RESOLVED_ON} >= ? THEN 1 ELSE 0 END)
                     AS resolvedThisWeek,
                   SUM(CASE WHEN is_open = 0 THEN 1 ELSE 0 END) AS resolvedComplaints,
                   SUM(CASE WHEN received_at >= DATEADD(DAY, -7, SYSUTCDATETIME()) THEN 1 ELSE 0 END)
                     AS receivedLast7Days
            FROM dbo.vw_complaint_list WHERE 1 = 1{area}""",
        start_of(today), start_of(week_start), *params,
    )
    totals = {k: v or 0 for k, v in totals.items()}
    return {
        **totals,
        'unseenAlerts': count_alerts(user, 'unseen'),
        'openAlerts': count_alerts(user, 'open'),
        # India dates the counts above use, so the frontend links filter exactly the same rows
        'today': today.isoformat(),
        'weekStart': week_start.isoformat(),
        'areaName': None if not user.geo_scope else query_one(
            'SELECT name_en AS n FROM dbo.geo_node WHERE code = ?', user.geo_scope)['n'],
    }


@router.get('/needs-action')
def needs_action(limit: int = 5, user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    """Overdue first, then by due date. `total` counts every matching complaint, not just the ones returned."""
    area, params = area_clause(user)
    where = f"""is_open = 1 AND (is_overdue = 1 OR due_at <= DATEADD(HOUR, {DUE_SOON_HOURS}, SYSUTCDATETIME())
                OR priority_code IN {URGENT_PRIORITIES}){area}"""
    total = query_one(f'SELECT COUNT(*) AS n FROM dbo.vw_complaint_list WHERE {where}', *params)['n']
    items = query(
        f"""SELECT TOP (?) ticket_no AS ticketNo, place_name AS placeName, place_name_mr AS placeNameMr,
                   ward_name AS wardName, category_code AS category, category_name AS categoryName,
                   category_name_mr AS categoryNameMr, priority_code AS priority, priority_name AS priorityName,
                   priority_level AS priorityLevel, due_at AS dueAt, is_overdue AS isOverdue,
                   status_code AS status, status_name AS statusName,
                   COALESCE(assigned_user_name, assigned_cadre_name) AS assignedTo
            FROM dbo.vw_complaint_list WHERE {where}
            ORDER BY is_overdue DESC, due_at ASC, priority_level ASC, complaint_id ASC""",
        min(max(limit, 1), 20), *params,
    )
    return {'total': total, 'items': items}
