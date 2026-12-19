"""
Dashboard numbers. Every query reads dbo.vw_complaint_list (the same view as /api/complaints) and applies the
same area limit, so each number equals the rows the matching Grievances link lists.

GET /api/dashboard/summary        KPI strip: open, overdue, new today, resolved this week, unseen alerts
GET /api/dashboard/needs-action   open complaints that are overdue, due within 24 h, or Critical/High priority
GET /api/dashboard/wards          wards with the most open complaints; received vs the previous period
GET /api/dashboard/trend          received vs resolved per India day
GET /api/dashboard/breakdown      received by category or by government office: top 5 and "Other"

wards, trend and breakdown take `from` / `to` (India dates, default the last 30 days); summary and
needs-action show current state and ignore dates. Every endpoint takes `ward` (a ward code, as in the Grievances
`ward` filter): only complaints in that ward are counted, so each number still equals the rows its link opens.

No citizen name, mobile or address is ever returned here.
"""

from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Request

from app.api.routes.alerts import count_alerts
from app.api.routes.complaints import IST, RESOLVED_ON, RESOLVED_STATUSES, _utc
from app.core.auth import CurrentUser, require
from app.core.db import query, query_one
from app.core.errors import invalid

router = APIRouter(prefix='/dashboard', tags=['dashboard'])

URGENT_PRIORITIES = "('CRITICAL', 'HIGH')"
DUE_SOON_HOURS = 24


def area_clause(user: CurrentUser, ward: str | None = None) -> tuple[str, list]:
    """Field staff: only complaints in their area (same rule as /api/complaints); plus the dashboard ward filter."""
    clause, params = '', []
    if user.geo_scope:
        clause, params = ' AND geo_code IN (SELECT code FROM dbo.fn_geo_descendants(?))', [user.geo_scope]
    if ward:
        clause, params = clause + ' AND ward_code = ?', params + [ward]
    return clause, params


def india_today():
    return datetime.now(IST).date()


@router.get('/summary')
def summary(ward: str | None = None, user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    today = india_today()
    week_start = today - timedelta(days=today.weekday())  # Monday
    area, params = area_clause(user, ward)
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
        'unseenAlerts': count_alerts(user, 'unseen', ward),
        'openAlerts': count_alerts(user, 'open', ward),
        'ward': ward,
        # India dates the counts above use, so the frontend links filter exactly the same rows
        'today': today.isoformat(),
        'weekStart': week_start.isoformat(),
        'areaName': None if not user.geo_scope else query_one(
            'SELECT name_en AS n FROM dbo.geo_node WHERE code = ?', user.geo_scope)['n'],
    }


@router.get('/needs-action')
def needs_action(limit: int = 5, ward: str | None = None,
                 user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    """Overdue first, then by due date. `total` counts every matching complaint, not just the ones returned."""
    area, params = area_clause(user, ward)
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


# ------------------------------------------------------------------ date-ranged blocks (the dashboard date filter)

MAX_RANGE_DAYS = 366
DEFAULT_RANGE_DAYS = 30


def date_range(date_from: str | None, date_to: str | None) -> tuple[date, date]:
    """India dates [from, to], both included. Default: the last 30 days, today included."""
    try:
        end = date.fromisoformat(date_to) if date_to else india_today()
        start = date.fromisoformat(date_from) if date_from else end - timedelta(days=DEFAULT_RANGE_DAYS - 1)
    except ValueError:
        raise invalid('Dates must be YYYY-MM-DD')
    if start > end:
        raise invalid('The start date must be on or before the end date')
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise invalid(f'Choose at most {MAX_RANGE_DAYS} days')
    return start, end


def utc_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """India midnight at `start` and the midnight after `end`, in UTC: `received_at >= ? AND < ?`"""
    return (_utc(datetime(start.year, start.month, start.day)),
            _utc(datetime(end.year, end.month, end.day) + timedelta(days=1)))


def _range_out(start: date, end: date) -> dict:
    return {'from': start.isoformat(), 'to': end.isoformat(), 'days': (end - start).days + 1}


def _filter_out(start: date, end: date, ward: str | None) -> dict:
    return {**_range_out(start, end), 'ward': ward}


@router.get('/wards')
def wards(request: Request, to: str | None = None, limit: int = 5, ward: str | None = None,
          user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    """Wards (villages, prabhags, the council) with the most open complaints, plus complaints received in the
    range and in the period of the same length just before it. Field staff see only their own villages."""
    start, end = date_range(request.query_params.get('from'), to)
    days = (end - start).days + 1
    prev_start, prev_end = start - timedelta(days=days), start - timedelta(days=1)
    cur_lo, cur_hi = utc_bounds(start, end)
    prev_lo, prev_hi = utc_bounds(prev_start, prev_end)
    area, params = area_clause(user, ward)
    items = query(
        f"""SELECT TOP (?) ward_code AS code, MAX(ward_name) AS name, MAX(ward_name_mr) AS nameMr,
                   SUM(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) AS openComplaints,
                   SUM(CASE WHEN is_overdue = 1 THEN 1 ELSE 0 END) AS overdueComplaints,
                   SUM(CASE WHEN received_at >= ? AND received_at < ? THEN 1 ELSE 0 END) AS received,
                   SUM(CASE WHEN received_at >= ? AND received_at < ? THEN 1 ELSE 0 END) AS previousReceived
            FROM dbo.vw_complaint_list
            WHERE ward_code IS NOT NULL{area}
            GROUP BY ward_code
            HAVING SUM(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) > 0
                OR SUM(CASE WHEN received_at >= ? AND received_at < ? THEN 1 ELSE 0 END) > 0
            ORDER BY openComplaints DESC, overdueComplaints DESC, received DESC, name""",
        min(max(limit, 1), 20), cur_lo, cur_hi, prev_lo, prev_hi, *params, cur_lo, cur_hi,
    )
    # Field staff: how many wards their area has. With only one, the block tells them nothing new.
    place_count = None
    if user.geo_scope:
        place_count = query_one("""SELECT COUNT(*) AS n FROM dbo.fn_geo_descendants(?) d
                                   JOIN dbo.geo_node g ON g.code = d.code
                                   JOIN dbo.geo_level l ON l.code = g.level_code AND l.is_ward = 1""",
                                user.geo_scope)['n']
    return {**_filter_out(start, end, ward), 'previous': _range_out(prev_start, prev_end),
            'scope': 'area' if user.geo_scope else 'constituency', 'placeCount': place_count, 'items': items}


@router.get('/trend')
def trend(request: Request, to: str | None = None, ward: str | None = None,
          user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    """Per India day in the range: complaints received, and complaints resolved (Resolved or Closed, on the day
    they were resolved). Days with none are included as 0."""
    start, end = date_range(request.query_params.get('from'), to)
    lo, hi = utc_bounds(start, end)
    area, params = area_clause(user, ward)
    # India day of a UTC timestamp: add 5 h 30 min, then take the date
    received = query(f"""SELECT CAST(DATEADD(MINUTE, 330, received_at) AS DATE) AS day, COUNT(*) AS n
                         FROM dbo.vw_complaint_list WHERE received_at >= ? AND received_at < ?{area}
                         GROUP BY CAST(DATEADD(MINUTE, 330, received_at) AS DATE)""", lo, hi, *params)
    resolved = query(f"""SELECT CAST(DATEADD(MINUTE, 330, {RESOLVED_ON}) AS DATE) AS day, COUNT(*) AS n
                         FROM dbo.vw_complaint_list
                         WHERE status_code IN {RESOLVED_STATUSES} AND {RESOLVED_ON} >= ?
                           AND {RESOLVED_ON} < ?{area}
                         GROUP BY CAST(DATEADD(MINUTE, 330, {RESOLVED_ON}) AS DATE)""", lo, hi, *params)
    got = {r['day']: r['n'] for r in received}
    done = {r['day']: r['n'] for r in resolved}
    series = []
    for i in range((end - start).days + 1):
        d = (start + timedelta(days=i)).isoformat()
        series.append({'date': d, 'received': got.get(d, 0), 'resolved': done.get(d, 0)})
    return {**_filter_out(start, end, ward), 'received': sum(got.values()), 'resolved': sum(done.values()),
            'series': series}


_BREAKDOWN = {
    'category': ('category_code', 'category_name', 'category_name_mr'),
    'department': ('department_code', 'department_name', 'CAST(NULL AS NVARCHAR(200))'),
}


@router.get('/breakdown')
def breakdown(request: Request, by: Literal['category', 'department'], to: str | None = None, limit: int = 5,
              ward: str | None = None,
              user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    """Complaints received in the range, by category or by government office: the top ones, then "Other"."""
    start, end = date_range(request.query_params.get('from'), to)
    lo, hi = utc_bounds(start, end)
    code, name, name_mr = _BREAKDOWN[by]
    area, params = area_clause(user, ward)
    rows = query(f"""SELECT {code} AS code, MAX({name}) AS name, MAX({name_mr}) AS nameMr, COUNT(*) AS received,
                            SUM(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) AS openComplaints
                     FROM dbo.vw_complaint_list WHERE received_at >= ? AND received_at < ?{area}
                     GROUP BY {code} ORDER BY received DESC, name""", lo, hi, *params)
    limit = min(max(limit, 1), 20)
    top, rest = rows[:limit], rows[limit:]
    return {**_filter_out(start, end, ward), 'by': by, 'total': sum(r['received'] for r in rows), 'items': top,
            'other': {'received': sum(r['received'] for r in rest), 'groups': len(rest)}}


@router.get('/map')
def ward_map(request: Request, to: str | None = None, user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    """Every ward (village, prabhag, the council) with its point or boundary when known, and its open, overdue
    and received (in the range) complaint counts. Wards without a location are listed too, so none is hidden."""
    start, end = date_range(request.query_params.get('from'), to)
    lo, hi = utc_bounds(start, end)
    area, params = area_clause(user)
    counts = {r['code']: r for r in query(
        f"""SELECT ward_code AS code,
                   SUM(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) AS openComplaints,
                   SUM(CASE WHEN is_overdue = 1 THEN 1 ELSE 0 END) AS overdueComplaints,
                   SUM(CASE WHEN received_at >= ? AND received_at < ? THEN 1 ELSE 0 END) AS received
            FROM dbo.vw_complaint_list WHERE ward_code IS NOT NULL{area} GROUP BY ward_code""", lo, hi, *params)}
    scope = ''
    scope_params: list = []
    if user.geo_scope:
        scope, scope_params = ' AND g.code IN (SELECT code FROM dbo.fn_geo_descendants(?))', [user.geo_scope]
    wards = query(f"""SELECT g.code, g.name_en AS name, g.name_mr AS nameMr, g.level_code AS level,
                             g.latitude AS lat, g.longitude AS lon, g.boundary_geojson AS boundary
                      FROM dbo.geo_node g JOIN dbo.geo_level l ON l.code = g.level_code AND l.is_ward = 1
                      WHERE g.active = 1{scope} ORDER BY g.name_en""", *scope_params)
    items = []
    for w in wards:
        c = counts.get(w['code'], {})
        items.append({**w, 'lat': float(w['lat']) if w['lat'] is not None else None,
                      'lon': float(w['lon']) if w['lon'] is not None else None,
                      'openComplaints': c.get('openComplaints', 0), 'overdueComplaints': c.get('overdueComplaints', 0),
                      'received': c.get('received', 0)})
    return {**_filter_out(start, end, None), 'items': items}
