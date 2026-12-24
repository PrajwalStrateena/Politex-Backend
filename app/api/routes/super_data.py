"""
Super Data: one ready-made contact list of everyone the MLA office has helped, read from dbo.vw_super_data:
citizens whose complaints were resolved, people in the Work done register, and people who invited the MLA to
an event (Events).

GET  /api/super-data    page, pageSize, search (name, village, what was done), source (COMPLAINT / WORK / EVENT),
                        from / to (India dates, on the date it was done)

The full number is returned only to roles with pii.reveal; each page that returns full numbers is written to the
audit log (REVEAL). Others get ******1234. Field staff see only their area.
"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Request

from app.core.auth import CurrentUser, audit, require
from app.core.db import query, query_one
from app.core.errors import invalid
from app.services import pii

router = APIRouter(prefix='/super-data', tags=['super data'])


@router.get('')
def super_data(request: Request, page: int = 0, pageSize: int = 50, search: str | None = None,
               source: Literal['COMPLAINT', 'WORK', 'EVENT'] | None = None,
               to: str | None = None, user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    where, params = ['1 = 1'], []
    if user.geo_scope:
        where.append('geo_code IN (SELECT code FROM dbo.fn_geo_descendants(?))')
        params.append(user.geo_scope)
    if search and search.strip():
        needle = f'%{search.strip()}%'
        where.append('(person_name LIKE ? OR place_name LIKE ? OR place_name_mr LIKE ? OR ward_name LIKE ? '
                     'OR what_en LIKE ? OR details LIKE ?)')
        params += [needle] * 6
    if source:
        where.append('source = ?')
        params.append(source)
    try:
        if date_from := request.query_params.get('from'):
            where.append('done_on >= ?')
            params.append(date.fromisoformat(date_from))
        if to:
            where.append('done_on <= ?')
            params.append(date.fromisoformat(to))
    except ValueError:
        raise invalid('Dates must be YYYY-MM-DD')
    clause = ' AND '.join(where)
    page, pageSize = max(page, 0), min(max(pageSize, 1), 200)

    total = query_one(f'SELECT COUNT(*) AS n FROM dbo.vw_super_data WHERE {clause}', *params)['n']
    rows = query(
        f"""SELECT source, source_ref AS ref, person_name AS name, person_mobile AS mobile, mobile_last4 AS last4,
                   place_name AS place, place_name_mr AS placeMr, ward_name AS ward,
                   what_en AS what, what_mr AS whatMr, details, done_on AS doneOn
            FROM dbo.vw_super_data WHERE {clause}
            ORDER BY done_on DESC, person_name OFFSET ? ROWS FETCH NEXT ? ROWS ONLY""",
        *params, page * pageSize, pageSize,
    )
    full = user.can('pii.reveal')
    revealed = 0
    for r in rows:
        encrypted, last4 = r.pop('mobile'), r.pop('last4')
        if full and encrypted:
            r['mobile'] = pii.decrypt(encrypted)
            revealed += 1
        else:
            r['mobile'] = f'******{last4}' if last4 else None
    if revealed:
        audit('REVEAL', 'super_data', 'list', user.code, request, f'mobiles of {revealed} people (page {page})')
    return {'items': rows, 'page': page, 'pageSize': pageSize, 'total': total}

