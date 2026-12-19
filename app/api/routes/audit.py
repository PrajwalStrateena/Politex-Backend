"""
The audit log (dbo.audit_log): who did what, when, from which computer.

GET  /api/audit          needs users.manage. Filters: action, table, user, key (ticket or record), from, to
                         (India dates); newest first, paged
POST /api/audit/export   any signed-in user; the screens call it after downloading a CSV, so exports are recorded

Rows name the record and the fields that changed, never citizen details themselves.
"""

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.api.routes.complaints import _utc
from app.core.auth import CurrentUser, audit, current_user, require
from app.core.db import query, query_one
from app.core.errors import invalid

router = APIRouter(prefix='/audit', tags=['audit'])


@router.get('')
def list_audit(request: Request, action: str | None = None, table: str | None = None, user_code: str | None = None,
               key: str | None = None, to: str | None = None, page: int = 0, pageSize: int = 50,
               user: CurrentUser = Depends(require('users.manage'))) -> dict:
    where, params = ['1 = 1'], []
    for value, clause in ((action, 'a.action = ?'), (table, 'a.table_name = ?'), (user_code, 'a.user_code = ?')):
        if value:
            where.append(clause)
            params.append(value)
    if key:
        where.append('a.record_key LIKE ?')
        params.append(f'%{key.strip()}%')
    try:
        if date_from := request.query_params.get('from'):
            where.append('a.created_at >= ?')
            params.append(_utc(datetime.fromisoformat(date_from)))
        if to:
            where.append('a.created_at < ?')
            params.append(_utc(datetime.fromisoformat(to) + timedelta(days=1)))
    except ValueError:
        raise invalid('Dates must be YYYY-MM-DD')
    clause = ' AND '.join(where)
    page, pageSize = max(page, 0), min(max(pageSize, 1), 200)
    total = query_one(f'SELECT COUNT(*) AS n FROM dbo.audit_log a WHERE {clause}', *params)['n']
    items = query(f"""SELECT a.audit_id AS id, a.created_at AS at, a.action, a.table_name AS [table],
                             a.record_key AS [key], JSON_VALUE(a.changes, '$.note') AS note,
                             a.user_code AS userCode, u.full_name AS userName, a.ip_address AS ip
                      FROM dbo.audit_log a LEFT JOIN dbo.app_user u ON u.code = a.user_code
                      WHERE {clause} ORDER BY a.audit_id DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY""",
                  *params, page * pageSize, pageSize)
    return {'items': items, 'page': page, 'pageSize': pageSize, 'total': total}


@router.get('/options')
def options(user: CurrentUser = Depends(require('users.manage'))) -> dict:
    return {
        'actions': [r['v'] for r in query('SELECT DISTINCT action AS v FROM dbo.audit_log ORDER BY action')],
        'tables': [r['v'] for r in query('SELECT DISTINCT table_name AS v FROM dbo.audit_log ORDER BY table_name')],
    }


class ExportIn(BaseModel):
    what: str = Field(min_length=1, max_length=64, description='e.g. masters/user')
    rows: int = Field(ge=0)
    filters: str | None = Field(default=None, max_length=300)


@router.post('/export', status_code=204)
def record_export(body: ExportIn, request: Request, user: CurrentUser = Depends(current_user)) -> None:
    note = f'{body.rows} rows' + (f'; {body.filters}' if body.filters else '')
    audit('EXPORT', body.what, 'csv', user.code, request, note)
