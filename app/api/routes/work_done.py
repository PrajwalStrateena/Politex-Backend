"""
Work done: help the MLA office gave a person outside the complaint process (a job referral, a scheme benefit,
medical help, an admission, a certificate…), one row per person helped.

GET    /api/work-done/meta    the types of help
GET    /api/work-done         page, pageSize, search (name, village, description), type,
                              from / to (India dates, on the date of the help)
POST   /api/work-done         record help given (grievances.assign)
PUT    /api/work-done/{id}    change it (grievances.assign)
DELETE /api/work-done/{id}    remove it, e.g. when the person asks (grievances.close)

Mobiles are encrypted like complaint mobiles. The full number is returned only to roles with pii.reveal; each
page that returns full numbers is written to the audit log (REVEAL). Field staff see and record only their area.
"""

from datetime import date

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator

from app.api.routes.complaints import _in_scope, pii_mobile
from app.core.auth import CurrentUser, audit, require
from app.core.db import query, query_one, transaction
from app.core.errors import invalid, not_found
from app.services import pii

router = APIRouter(prefix='/work-done', tags=['work done'])


class WorkIn(BaseModel):
    type: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=2, max_length=120)
    mobile: str | None = Field(default=None, max_length=20)
    geoId: str = Field(min_length=1, description='Village or ward the person belongs to')
    description: str = Field(min_length=5, max_length=1000)
    date: date

    @field_validator('name', 'description')
    @classmethod
    def _trim(cls, v: str) -> str:
        return v.strip()


def _checked(body: WorkIn, user: CurrentUser, keep_mobile_of: int | None = None) -> tuple:
    """Column values for an insert or update. On update, a body without `mobile` keeps the saved number."""
    if not query_one('SELECT 1 AS ok FROM dbo.work_type WHERE code = ? AND active = 1', body.type):
        raise invalid('Choose a type of help', [{'field': 'type', 'message': 'Unknown type'}])
    if not query_one('SELECT 1 AS ok FROM dbo.geo_node WHERE code = ?', body.geoId) or not _in_scope(user, body.geoId):
        raise invalid('Choose a village or ward', [{'field': 'geoId', 'message': 'Unknown or outside your area'}])
    if body.date > date.today():
        raise invalid('The date cannot be in the future', [{'field': 'date', 'message': 'Future date'}])
    mobile = None
    if body.mobile and body.mobile.strip():
        mobile = pii_mobile(body.mobile)
        if mobile is None:
            raise invalid('Enter a valid 10-digit mobile number', [{'field': 'mobile', 'message': 'Invalid mobile'}])
    mobile_cols = pii.mobile_columns(mobile)
    if keep_mobile_of is not None and 'mobile' not in body.model_fields_set:
        saved = query_one('SELECT person_mobile AS m, mobile_hash AS h, mobile_last4 AS l FROM dbo.work_record '
                          'WHERE work_id = ?', keep_mobile_of)
        mobile_cols = (saved['m'], saved['h'], saved['l'])
    return (body.type, body.name, *mobile_cols, body.geoId, body.description, body.date)


def _row(work_id: int, user: CurrentUser) -> dict:
    row = query_one('SELECT work_id, geo_code FROM dbo.work_record WHERE work_id = ?', work_id)
    # Outside the user's area looks the same as not existing
    if row is None or not _in_scope(user, row['geo_code']):
        raise not_found(f'Record {work_id} not found')
    return row


@router.get('/meta')
def meta(user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    return {'types': query("""SELECT code AS value, name_en AS label, name_mr AS labelMr FROM dbo.work_type
                              WHERE active = 1 ORDER BY sort_order""")}


@router.get('')
def list_work(request: Request, page: int = 0, pageSize: int = 50, search: str | None = None,
              type: str | None = None, to: str | None = None,
              user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    where, params = ['1 = 1'], []
    if user.geo_scope:
        where.append('w.geo_code IN (SELECT code FROM dbo.fn_geo_descendants(?))')
        params.append(user.geo_scope)
    if search and search.strip():
        needle = f'%{search.strip()}%'
        where.append('(w.person_name LIKE ? OR w.description LIKE ? OR g.name_en LIKE ? OR g.name_mr LIKE ?)')
        params += [needle] * 4
    if type:
        where.append('w.work_type = ?')
        params.append(type)
    try:
        if date_from := request.query_params.get('from'):
            where.append('w.work_date >= ?')
            params.append(date.fromisoformat(date_from))
        if to:
            where.append('w.work_date <= ?')
            params.append(date.fromisoformat(to))
    except ValueError:
        raise invalid('Dates must be YYYY-MM-DD')
    clause = ' AND '.join(where)
    page, pageSize = max(page, 0), min(max(pageSize, 1), 200)
    base = 'FROM dbo.work_record w JOIN dbo.geo_node g ON g.code = w.geo_code'

    total = query_one(f'SELECT COUNT(*) AS n {base} WHERE {clause}', *params)['n']
    rows = query(
        f"""SELECT w.work_id AS id, w.work_type AS type, t.name_en AS typeName, t.name_mr AS typeNameMr,
                   w.person_name AS name, w.person_mobile AS mobile, w.mobile_last4 AS last4,
                   w.geo_code AS geoId, g.name_en AS place, g.name_mr AS placeMr, wg.name_en AS ward,
                   w.description, w.work_date AS date,
                   u.full_name AS recordedBy
            {base} JOIN dbo.work_type t ON t.code = w.work_type
            OUTER APPLY dbo.fn_geo_ward(w.geo_code) wd
            LEFT JOIN dbo.geo_node wg ON wg.code = wd.ward_code
            LEFT JOIN dbo.app_user u ON u.code = w.created_by
            WHERE {clause}
            ORDER BY w.work_date DESC, w.work_id DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY""",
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
        audit('REVEAL', 'work_record', 'list', user.code, request, f'mobiles of {revealed} people helped (page {page})')
    return {'items': rows, 'page': page, 'pageSize': pageSize, 'total': total}


@router.post('', status_code=201)
def create_work(body: WorkIn, request: Request, user: CurrentUser = Depends(require('grievances.assign'))) -> dict:
    values = _checked(body, user)
    with transaction() as cur:
        cur.execute("""INSERT INTO dbo.work_record (work_type, person_name, person_mobile, mobile_hash, mobile_last4,
                                                    geo_code, description, work_date, created_by)
                       OUTPUT INSERTED.work_id VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", *values, user.code)
        work_id = cur.fetchone()[0]
        audit('INSERT', 'work_record', str(work_id), user.code, request, f'type={body.type}', cur=cur)
    return {'id': work_id}


@router.put('/{work_id}')
def update_work(work_id: int, body: WorkIn, request: Request,
                user: CurrentUser = Depends(require('grievances.assign'))) -> dict:
    _row(work_id, user)
    values = _checked(body, user, keep_mobile_of=work_id)
    with transaction() as cur:
        cur.execute("""UPDATE dbo.work_record SET work_type = ?, person_name = ?, person_mobile = ?, mobile_hash = ?,
                         mobile_last4 = ?, geo_code = ?, description = ?, work_date = ?,
                         updated_at = SYSUTCDATETIME()
                       WHERE work_id = ?""", *values, work_id)
        audit('UPDATE', 'work_record', str(work_id), user.code, request,
              'type, name, mobile, place, description, date', cur=cur)
    return {'id': work_id}


@router.delete('/{work_id}', status_code=204)
def delete_work(work_id: int, request: Request, user: CurrentUser = Depends(require('grievances.close'))) -> None:
    _row(work_id, user)
    with transaction() as cur:
        cur.execute('DELETE FROM dbo.work_record WHERE work_id = ?', work_id)
        audit('DELETE', 'work_record', str(work_id), user.code, request, cur=cur)
