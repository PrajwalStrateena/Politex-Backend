"""
Alerts raised by dbo.usp_run_alert_rules (hourly, see app/services/alert_job.py).

GET   /api/alerts               list: status (unseen | seen | resolved | open | all), rule, ward, from, to, paging
GET   /api/alerts/rules         the rules, for the filter
PATCH /api/alerts/{id}/seen     mark seen (who and when), audited; calling it again changes nothing

"Seen" is dbo.alert.acknowledged_by / acknowledged_at. "Resolved" (resolved_at) is set by the job when the
complaint behind the alert is no longer open. Field staff only see alerts in their area: an alert about a
place inside it, or about a complaint inside it.
"""

from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Request

from app.api.routes.complaints import _utc
from app.core.auth import CurrentUser, audit, require
from app.core.db import query, query_one, transaction
from app.core.errors import invalid, not_found

router = APIRouter(prefix='/alerts', tags=['alerts'])

AlertStatus = Literal['unseen', 'seen', 'resolved', 'open', 'all']

_STATUS = {
    'unseen': 'a.resolved_at IS NULL AND a.acknowledged_at IS NULL',
    'seen': 'a.resolved_at IS NULL AND a.acknowledged_at IS NOT NULL',
    'open': 'a.resolved_at IS NULL',
    'resolved': 'a.resolved_at IS NOT NULL',
    'all': '1 = 1',
}

_COLUMNS = """
  a.alert_id AS id, a.rule_code AS [rule], r.name_en AS ruleName, a.severity, a.title, a.detail,
  a.raised_at AS raisedAt, a.metric_value AS metricValue, a.baseline_value AS baselineValue,
  c.ticket_no AS ticketNo, a.geo_code AS geo, g.name_en AS placeName, g.name_mr AS placeNameMr,
  a.category_code AS category, cat.name_en AS categoryName,
  a.acknowledged_at AS seenAt, a.acknowledged_by AS seenBy, u.full_name AS seenByName, a.resolved_at AS resolvedAt,
  CASE WHEN a.resolved_at IS NOT NULL THEN 'resolved'
       WHEN a.acknowledged_at IS NOT NULL THEN 'seen' ELSE 'unseen' END AS status
"""

_FROM = """
FROM dbo.alert a
JOIN dbo.alert_rule r               ON r.code = a.rule_code
LEFT JOIN dbo.complaint c           ON c.complaint_id = a.complaint_id
LEFT JOIN dbo.geo_node g            ON g.code = a.geo_code
LEFT JOIN dbo.complaint_category cat ON cat.code = a.category_code
LEFT JOIN dbo.app_user u            ON u.code = a.acknowledged_by
"""


def _in_place(code: str) -> tuple[str, list]:
    return (' AND (a.geo_code IN (SELECT code FROM dbo.fn_geo_descendants(?))'
            ' OR c.geo_code IN (SELECT code FROM dbo.fn_geo_descendants(?)))', [code, code])


def scope_clause(user: CurrentUser, ward: str | None = None) -> tuple[str, list]:
    """Alerts in the user's area (nothing extra for constituency-wide users), and in `ward` when given."""
    clause, params = _in_place(user.geo_scope) if user.geo_scope else ('', [])
    if ward:
        more, more_params = _in_place(ward)
        clause, params = clause + more, params + more_params
    return clause, params


def count_alerts(user: CurrentUser, status: AlertStatus, ward: str | None = None) -> int:
    scope, params = scope_clause(user, ward)
    return query_one(f'SELECT COUNT(*) AS n {_FROM} WHERE {_STATUS[status]}{scope}', *params)['n']


def _one(alert_id: int, user: CurrentUser) -> dict:
    scope, params = scope_clause(user)
    row = query_one(f'SELECT {_COLUMNS} {_FROM} WHERE a.alert_id = ?{scope}', alert_id, *params)
    if row is None:  # outside the area looks the same as not existing
        raise not_found(f'Alert {alert_id} not found')
    return row


@router.get('')
def list_alerts(request: Request, status: AlertStatus = 'open', rule: str | None = None, to: str | None = None,
                ward: str | None = None,
                page: int = 0, pageSize: int = 25,
                user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    """Newest first. `from` / `to` are India dates (YYYY-MM-DD) on when the alert was raised."""
    where, params = [_STATUS[status]], []
    if rule:
        where.append('a.rule_code = ?')
        params.append(rule)
    try:
        if date_from := request.query_params.get('from'):
            where.append('a.raised_at >= ?')
            params.append(_utc(datetime.fromisoformat(date_from)))
        if to:
            where.append('a.raised_at < ?')
            params.append(_utc(datetime.fromisoformat(to) + timedelta(days=1)))
    except ValueError:
        raise invalid('Dates must be YYYY-MM-DD')
    scope, scope_params = scope_clause(user, ward)
    clause = ' AND '.join(where) + scope
    page, pageSize = max(page, 0), min(max(pageSize, 1), 100)
    total = query_one(f'SELECT COUNT(*) AS n {_FROM} WHERE {clause}', *params, *scope_params)['n']
    items = query(f'SELECT {_COLUMNS} {_FROM} WHERE {clause} ORDER BY a.raised_at DESC, a.alert_id DESC '
                  'OFFSET ? ROWS FETCH NEXT ? ROWS ONLY', *params, *scope_params, page * pageSize, pageSize)
    return {'items': items, 'page': page, 'pageSize': pageSize, 'total': total}


@router.get('/rules')
def rules(user: CurrentUser = Depends(require('grievances.view'))) -> list[dict]:
    return query('SELECT code AS value, name_en AS label, severity, active FROM dbo.alert_rule ORDER BY name_en')


@router.patch('/{alert_id}/seen')
def mark_seen(alert_id: int, request: Request,
              user: CurrentUser = Depends(require('grievances.assign'))) -> dict:
    alert = _one(alert_id, user)
    if alert['seenAt'] is None:
        with transaction() as cur:
            # The WHERE keeps the first person's name if two people press it at once
            cur.execute('UPDATE dbo.alert SET acknowledged_by = ?, acknowledged_at = SYSUTCDATETIME() '
                        'WHERE alert_id = ? AND acknowledged_at IS NULL', user.code, alert_id)
            if cur.rowcount:
                audit('UPDATE', 'alert', str(alert_id), user.code, request, 'Marked seen', cur=cur)
    return _one(alert_id, user)
