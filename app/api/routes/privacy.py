"""
Privacy administration (needs users.manage: System administrator, MLA, PA).

GET  /api/privacy/settings        retention period and privacy contact
PUT  /api/privacy/settings        change them (audited)
GET  /api/privacy/erase/preview   ?ticket= or ?mobile=: the complaints a deletion request would cover
POST /api/privacy/erase           remove a citizen's details from those complaints (audited, cannot be undone)
POST /api/privacy/retention/run   apply the retention period now (it also runs every day)

GET  /api/privacy/contact         the privacy contact, for every signed-in user (shown in the app)
GET  /api/privacy/processors      who processes citizens' data, where, and the contract status (P03)
PUT  /api/privacy/processors      the office's own entries and the contract status of each (audited)
"""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.api.routes.complaints import _complaint_id, pii_mobile
from app.core.auth import CurrentUser, audit, current_user, require
from app.core.db import query, transaction
from app.core.errors import invalid, not_found
from app.services import pii, privacy, processors

router = APIRouter(prefix='/privacy', tags=['privacy'])

_SETTINGS = {
    'retentionClosedDays': 'retention_closed_days',
    'contactName': 'privacy_contact_name',
    'contactPhone': 'privacy_contact_phone',
    'contactEmail': 'privacy_contact_email',
}


def _settings() -> dict:
    rows = {r['k']: r['v'] for r in query('SELECT setting_key AS k, setting_value AS v FROM dbo.app_setting '
                                         'WHERE setting_key IN (?, ?, ?, ?)', *_SETTINGS.values())}
    out = {field: rows.get(key) or None for field, key in _SETTINGS.items()}
    out['retentionClosedDays'] = privacy.retention_days()
    return out


@router.get('/contact')
def contact(user: CurrentUser = Depends(current_user)) -> dict:
    s = _settings()
    return {'name': s['contactName'], 'phone': s['contactPhone'], 'email': s['contactEmail']}


@router.get('/settings')
def get_settings_(user: CurrentUser = Depends(require('users.manage'))) -> dict:
    return _settings()


class SettingsIn(BaseModel):
    retentionClosedDays: int | None = Field(default=None, ge=30, le=3650,
                                            description='Empty turns retention off')
    contactName: str | None = Field(default=None, max_length=120)
    contactPhone: str | None = Field(default=None, max_length=20)
    contactEmail: str | None = Field(default=None, max_length=120)


@router.put('/settings')
def put_settings(body: SettingsIn, request: Request, user: CurrentUser = Depends(require('users.manage'))) -> dict:
    values = body.model_dump()
    with transaction() as cur:
        for field, key in _SETTINGS.items():
            value = values[field]
            text = '' if value is None else str(value).strip()
            cur.execute('UPDATE dbo.app_setting SET setting_value = ? WHERE setting_key = ?', text, key)
        audit('UPDATE', 'app_setting', 'privacy', user.code, request,
              f'Retention {values["retentionClosedDays"] or "off"} days; privacy contact updated', cur=cur)
    return _settings()


class EraseTarget(BaseModel):
    ticket: str | None = None
    mobile: str | None = None


def _targets(target: EraseTarget, user: CurrentUser) -> list[dict]:
    """The complaints of one citizen: one ticket, or every complaint with their mobile number."""
    if target.ticket:
        ids = [_complaint_id(target.ticket.strip().upper(), user)]
    elif target.mobile:
        mobile = pii_mobile(target.mobile)
        if not mobile:
            raise invalid('Enter a 10-digit mobile number', [{'field': 'mobile', 'message': 'Invalid'}])
        ids = [r['id'] for r in query('SELECT complaint_id AS id FROM dbo.complaint WHERE citizen_mobile_hash = ?',
                                      pii.mobile_hash(mobile))]
    else:
        raise invalid('Give a ticket number or a mobile number')
    if not ids:
        raise not_found('No complaint has this mobile number')
    marks = ','.join('?' * len(ids))
    return query(f"""SELECT complaint_id AS id, ticket_no AS ticketNo, received_at AS receivedAt,
                            status_name AS statusName, category_name AS categoryName, place_name AS placeName,
                            anonymised_at AS anonymisedAt
                     FROM dbo.vw_complaint_list WHERE complaint_id IN ({marks}) ORDER BY received_at DESC""", *ids)


@router.get('/erase/preview')
def erase_preview(ticket: str | None = None, mobile: str | None = None,
                  user: CurrentUser = Depends(require('users.manage'))) -> dict:
    rows = _targets(EraseTarget(ticket=ticket, mobile=mobile), user)
    return {'items': [{k: v for k, v in r.items() if k != 'id'} for r in rows]}


class EraseIn(EraseTarget):
    reason: str = Field(min_length=5, max_length=300)


@router.post('/erase')
def erase(body: EraseIn, request: Request, user: CurrentUser = Depends(require('users.manage'))) -> dict:
    rows = _targets(body, user)
    with transaction() as cur:
        done = privacy.anonymise([r['id'] for r in rows], f'deletion request: {body.reason.strip()}', user.code, cur)
        for r in rows:
            if r['anonymisedAt'] is None:
                audit('ERASE', 'complaint', r['ticketNo'], user.code, request, body.reason.strip()[:300], cur=cur)
    return {'erased': done, 'tickets': [r['ticketNo'] for r in rows]}


@router.post('/retention/run')
def retention_run(request: Request, user: CurrentUser = Depends(require('users.manage'))) -> dict:
    return privacy.run_retention(user.code, request)


@router.get('/processors')
def get_processors(user: CurrentUser = Depends(require('users.manage'))) -> list[dict]:
    return processors.full_list()


class ProcessorsIn(BaseModel):
    items: list[processors.Processor] = Field(max_length=50)


@router.put('/processors')
def put_processors(body: ProcessorsIn, request: Request,
                   user: CurrentUser = Depends(require('users.manage'))) -> list[dict]:
    names = [p.name.strip().lower() for p in body.items]
    if len(set(names)) != len(names):
        raise invalid('Each processor can be listed once.')
    saved = processors.save(body.items)
    audit('UPDATE', 'app_setting', 'data_processors', user.code, request,
          f'{len(body.items)} entries; contracts pending: {", ".join(processors.pending_contracts()) or "none"}')
    return saved
