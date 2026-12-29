"""
Reports with names and mobile numbers: the people behind the AI assistant's counts, read straight from the
database for export (Excel / CSV). They never pass through the AI: the assistant sees counts only
(app/services/office_facts.py), and this list goes only to the signed-in user's screen.

GET /api/reports/people   kind: resolved | received | open | overdue | work | superdata
                          from / to (India dates; for open and overdue, when the complaint came in), place
                          (a village, ward or tehsil code: everything inside it), category (complaint issue)

Full numbers only for roles with pii.reveal (others get ******1234); every list with full numbers is written to
the audit log (EXPORT). Field staff get their own area only. Complaints side of the purpose wall.
"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Request

from app.core.auth import CurrentUser, audit, require
from app.core.db import query, query_one
from app.core.errors import invalid
from app.services import pii

router = APIRouter(prefix='/reports', tags=['reports'])

MAX_ROWS = 5000
Kind = Literal['resolved', 'received', 'open', 'overdue', 'work', 'superdata']
DONE_ON = 'CAST(DATEADD(MINUTE, 330, COALESCE(v.resolved_at, v.closed_at)) AS DATE)'
RECEIVED_ON = 'CAST(DATEADD(MINUTE, 330, v.received_at) AS DATE)'
TITLES = {'resolved': 'Complaints resolved', 'received': 'Complaints received', 'open': 'Open complaints',
          'overdue': 'Overdue complaints', 'work': 'People helped (Work done)', 'superdata': 'Super Data contacts'}


def _between(column: str, first: date | None, last: date | None) -> tuple[str, list]:
    clause, params = '', []
    if first:
        clause, params = f' AND {column} >= ?', [first]
    if last:
        clause, params = clause + f' AND {column} <= ?', params + [last]
    return clause, params


@router.get('/people')
def people(request: Request, kind: Kind, to: date | None = None, place: str | None = None,
           category: str | None = None, user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    try:
        first = date.fromisoformat(request.query_params['from']) if request.query_params.get('from') else None
    except ValueError:
        raise invalid('Dates must be YYYY-MM-DD') from None
    if first and to and first > to:
        raise invalid('The start date is after the end date')
    scope, scope_params = '', []
    for code in (user.geo_scope, place):
        if code:
            scope += ' AND {geo} IN (SELECT code FROM dbo.fn_geo_descendants(?))'
            scope_params.append(code)

    if kind in ('resolved', 'received', 'open', 'overdue'):
        dates, date_params = _between(DONE_ON if kind == 'resolved' else RECEIVED_ON, first, to)
        status = {'resolved': " AND v.status_code IN ('RESOLVED', 'CLOSED')", 'received': '',
                  'open': ' AND v.is_open = 1', 'overdue': ' AND v.is_overdue = 1'}[kind]
        cat, cat_params = (' AND v.category_code = ?', [category]) if category else ('', [])
        rows = query(
            f"""SELECT TOP {MAX_ROWS} v.ticket_no AS ref, v.citizen_name AS name, c.citizen_mobile AS mobile,
                       v.citizen_mobile_last4 AS last4, v.place_name AS place, v.ward_name AS ward,
                       v.category_name AS what, v.status_name AS status, v.department_name AS office,
                       {RECEIVED_ON} AS receivedOn, {DONE_ON} AS resolvedOn
                FROM dbo.vw_complaint_list v JOIN dbo.complaint c ON c.complaint_id = v.complaint_id
                WHERE v.anonymised_at IS NULL{status}{dates}{cat}{scope.format(geo='v.geo_code')}
                ORDER BY {DONE_ON if kind == 'resolved' else RECEIVED_ON} DESC, v.complaint_id DESC""",
            *date_params, *cat_params, *scope_params)
        columns = [('ref', 'Ticket'), ('name', 'Citizen name'), ('mobile', 'Mobile'), ('place', 'Village / ward'),
                   ('what', 'Issue'), ('status', 'Status'), ('office', 'Government office'),
                   ('receivedOn', 'Received on'), ('resolvedOn', 'Resolved on')]
    elif kind == 'work':
        dates, date_params = _between('w.work_date', first, to)
        rows = query(
            f"""SELECT TOP {MAX_ROWS} CAST(w.work_id AS VARCHAR(20)) AS ref, w.person_name AS name,
                       w.person_mobile AS mobile, w.mobile_last4 AS last4, g.name_en AS place,
                       COALESCE(grp.title, t.name_en) AS what, w.description AS details, w.work_date AS doneOn
                FROM dbo.work_record w JOIN dbo.work_type t ON t.code = w.work_type
                JOIN dbo.geo_node g ON g.code = w.geo_code
                LEFT JOIN dbo.scheme_work grp ON grp.scheme_work_id = w.scheme_work_id
                WHERE 1 = 1{dates}{scope.format(geo='w.geo_code')}
                ORDER BY w.work_date DESC, w.work_id DESC""", *date_params, *scope_params)
        columns = [('name', 'Name'), ('mobile', 'Mobile'), ('place', 'Village / ward'), ('what', 'Help given'),
                   ('details', 'Details'), ('doneOn', 'Date')]
    else:
        dates, date_params = _between('s.done_on', first, to)
        rows = query(
            f"""SELECT TOP {MAX_ROWS} s.source_ref AS ref, s.source, s.person_name AS name, s.person_mobile AS mobile,
                       s.mobile_last4 AS last4, s.place_name AS place, s.what_en AS what, s.done_on AS doneOn
                FROM dbo.vw_super_data s WHERE 1 = 1{dates}{scope.format(geo='s.geo_code')}
                ORDER BY s.done_on DESC, s.person_name""", *date_params, *scope_params)
        columns = [('name', 'Name'), ('mobile', 'Mobile'), ('place', 'Village / ward'), ('what', 'What was done'),
                   ('source', 'From'), ('doneOn', 'Date')]

    full = user.can('pii.reveal')
    for r in rows:
        encrypted, last4 = r.pop('mobile'), r.pop('last4')
        r['mobile'] = pii.decrypt(encrypted) if full and encrypted else (f'******{last4}' if last4 else None)
    if full and rows:
        note = '; '.join(f'{k}={v}' for k, v in (('kind', kind), ('from', first), ('to', to), ('place', place),
                                                  ('category', category)) if v)
        audit('EXPORT', 'reports', kind, user.code, request, f'{len(rows)} people with mobiles ({note})')
    place_name = query_one('SELECT name_en AS n FROM dbo.geo_node WHERE code = ?', place)['n'] if place else None
    return {'title': TITLES[kind] + (f' – {place_name}' if place_name else ''), 'columns': [
        {'key': k, 'label': label} for k, label in columns], 'rows': rows, 'fullNumbers': full,
        'truncated': len(rows) >= MAX_ROWS}
