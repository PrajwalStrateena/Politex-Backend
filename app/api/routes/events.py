"""
Events: functions the MLA is invited to or attends (weddings, inaugurations, party meetings…), for the calendar.
The person who gave the invitation is kept with their mobile and joins Super Data (source EVENT).

GET    /api/events/meta          the types of event
GET    /api/events/summary       replies pending, today, next 7 days (for the page header)
GET    /api/events               from / to (India dates, on the start; at most 100 days), status, type, search
GET    /api/events/{id}          one event
POST   /api/events               add an event or invitation (events.manage)
PUT    /api/events/{id}          change it (events.manage)
PATCH  /api/events/{id}/status   accept, decline, mark attended, cancel (events.manage)
DELETE /api/events/{id}          remove it (events.manage)

Times are sent as India time (2026-12-20T18:30) or with an offset, stored UTC and returned UTC (…Z).
Adding an invitation, moving or cancelling an event raises a notification for the office (the bell).
Mobiles are encrypted like complaint mobiles; full numbers only for pii.reveal, audited (REVEAL).
Field staff with events.view see only events in their area.
"""

from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator, model_validator

from app.api.routes.complaints import _in_scope, _utc, pii_mobile
from app.core.auth import CurrentUser, audit, require
from app.core.db import query, query_one, transaction
from app.core.errors import invalid, not_found
from app.services import pii
from app.services.notifications import notify

router = APIRouter(prefix='/events', tags=['events'])

EventStatus = Literal['INVITED', 'ACCEPTED', 'DECLINED', 'ATTENDED', 'CANCELLED']
STATUS_TEXT = {'INVITED': 'Invitation received', 'ACCEPTED': 'Will attend', 'DECLINED': 'Declined',
               'ATTENDED': 'Attended', 'CANCELLED': 'Cancelled'}
MAX_RANGE_DAYS = 100


class EventIn(BaseModel):
    type: str = Field(min_length=1, max_length=32)
    title: str | None = Field(default=None, max_length=200, description='Empty: the type and who invited')
    startsAt: datetime
    endsAt: datetime | None = None
    venue: str | None = Field(default=None, max_length=300)
    geoId: str | None = Field(default=None, description='Village or ward; empty when outside the constituency')
    status: EventStatus = 'INVITED'
    remindMinutes: int = Field(default=60, ge=0, le=1440)
    inviterName: str | None = Field(default=None, max_length=120)
    inviterOrg: str | None = Field(default=None, max_length=200)
    inviterMobile: str | None = Field(default=None, max_length=20)
    invitedOn: date | None = None
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator('title', 'venue', 'inviterName', 'inviterOrg', 'notes', 'geoId')
    @classmethod
    def _trim(cls, v: str | None) -> str | None:
        v = (v or '').strip()
        return v or None

    @model_validator(mode='after')
    def _times(self) -> 'EventIn':
        if self.endsAt is not None and _utc(self.endsAt) < _utc(self.startsAt):
            raise ValueError('The end time is before the start time')
        return self


class StatusIn(BaseModel):
    status: EventStatus


def _when(starts_utc: datetime) -> str:
    """Saturday 20 Dec, 6:30 PM (India time) for notification text."""
    local = starts_utc + timedelta(minutes=330)
    return local.strftime('%a %d %b, %I:%M %p').replace(' 0', ' ')


def _day_link(event_id: int, starts_utc: datetime) -> str:
    return f'/events?date={(starts_utc + timedelta(minutes=330)).date().isoformat()}&event={event_id}'


def _checked(body: EventIn, user: CurrentUser, keep_mobile_of: int | None = None) -> tuple:
    """Column values for an insert or update. On update, a body without `inviterMobile` keeps the saved number."""
    if not query_one('SELECT 1 AS ok FROM dbo.event_type WHERE code = ? AND active = 1', body.type):
        raise invalid('Choose a type of event', [{'field': 'type', 'message': 'Unknown type'}])
    if body.geoId:
        if not query_one('SELECT 1 AS ok FROM dbo.geo_node WHERE code = ?', body.geoId) or not _in_scope(user,
                                                                                                         body.geoId):
            raise invalid('Choose a village or ward', [{'field': 'geoId', 'message': 'Unknown or outside your area'}])
    elif user.geo_scope:
        raise invalid('Choose a village or ward in your area', [{'field': 'geoId', 'message': 'Required'}])
    mobile = None
    if body.inviterMobile and body.inviterMobile.strip():
        mobile = pii_mobile(body.inviterMobile)
        if mobile is None:
            raise invalid('Enter a valid 10-digit mobile number',
                          [{'field': 'inviterMobile', 'message': 'Invalid mobile'}])
        if not body.inviterName:
            raise invalid('Enter the name of the person who invited',
                          [{'field': 'inviterName', 'message': 'Required with a mobile'}])
    mobile_cols = pii.mobile_columns(mobile)
    if keep_mobile_of is not None and 'inviterMobile' not in body.model_fields_set:
        saved = query_one('SELECT inviter_mobile AS m, mobile_hash AS h, mobile_last4 AS l FROM dbo.event '
                          'WHERE event_id = ?', keep_mobile_of)
        mobile_cols = (saved['m'], saved['h'], saved['l'])
    # Whoever invited the MLA goes to Super Data, which is for calling them: name and mobile together
    if body.inviterName and mobile_cols[0] is None:
        raise invalid("Enter the inviter's 10-digit mobile number",
                      [{'field': 'inviterMobile', 'message': 'Required with the inviter'}])
    if not body.title:
        type_name = query_one('SELECT name_en AS n FROM dbo.event_type WHERE code = ?', body.type)['n']
        body.title = f'{type_name} – {body.inviterName}' if body.inviterName else type_name
    return (body.type, body.title, _utc(body.startsAt), _utc(body.endsAt) if body.endsAt else None, body.venue,
            body.geoId, body.status, body.remindMinutes, body.inviterName, body.inviterOrg, *mobile_cols,
            body.invitedOn, body.notes)


def _scope(user: CurrentUser) -> tuple[str, list]:
    if not user.geo_scope:
        return '', []
    return ' AND e.geo_code IN (SELECT code FROM dbo.fn_geo_descendants(?))', [user.geo_scope]


_COLUMNS = """
  e.event_id AS id, e.event_type AS type, t.name_en AS typeName, t.name_mr AS typeNameMr, e.title,
  e.starts_at AS startsAt, e.ends_at AS endsAt, e.venue, e.geo_code AS geoId, g.name_en AS place,
  g.name_mr AS placeMr, e.status, e.remind_minutes AS remindMinutes,
  e.inviter_name AS inviterName, e.inviter_org AS inviterOrg, e.inviter_mobile AS mobile, e.mobile_last4 AS last4,
  e.invited_on AS invitedOn, e.notes, u.full_name AS recordedBy, e.updated_at AS updatedAt
"""

_FROM = """
FROM dbo.event e
JOIN dbo.event_type t    ON t.code = e.event_type
LEFT JOIN dbo.geo_node g ON g.code = e.geo_code
LEFT JOIN dbo.app_user u ON u.code = e.created_by
"""


def _with_mobiles(rows: list[dict], user: CurrentUser, request: Request, what: str) -> list[dict]:
    full = user.can('pii.reveal')
    revealed = 0
    for r in rows:
        encrypted, last4 = r.pop('mobile'), r.pop('last4')
        if full and encrypted:
            r['inviterMobile'] = pii.decrypt(encrypted)
            revealed += 1
        else:
            r['inviterMobile'] = f'******{last4}' if last4 else None
    if revealed:
        audit('REVEAL', 'event', what, user.code, request, f'mobiles of {revealed} people who invited')
    return rows


def _row(event_id: int, user: CurrentUser) -> dict:
    scope, params = _scope(user)
    row = query_one(f'SELECT e.event_id, e.title, e.status, e.starts_at, e.venue, e.geo_code FROM dbo.event e '
                    f'WHERE e.event_id = ?{scope}', event_id, *params)
    # Outside the user's area looks the same as not existing
    if row is None:
        raise not_found(f'Event {event_id} not found')
    return row


@router.get('/meta')
def meta(user: CurrentUser = Depends(require('events.view'))) -> dict:
    return {'types': query("""SELECT code AS value, name_en AS label, name_mr AS labelMr FROM dbo.event_type
                              WHERE active = 1 ORDER BY sort_order""")}


@router.get('/summary')
def summary(user: CurrentUser = Depends(require('events.view'))) -> dict:
    scope, params = _scope(user)
    today = (datetime.utcnow() + timedelta(minutes=330)).date()
    day_start = _utc(datetime.combine(today, datetime.min.time()))
    counts = query_one(
        f"""SELECT
              SUM(CASE WHEN e.status = 'INVITED' AND e.starts_at >= SYSUTCDATETIME() THEN 1 ELSE 0 END) AS pending,
              SUM(CASE WHEN e.status IN ('INVITED', 'ACCEPTED', 'ATTENDED')
                        AND e.starts_at >= ? AND e.starts_at < DATEADD(DAY, 1, ?) THEN 1 ELSE 0 END) AS today,
              SUM(CASE WHEN e.status IN ('INVITED', 'ACCEPTED')
                        AND e.starts_at >= SYSUTCDATETIME() AND e.starts_at < DATEADD(DAY, 7, SYSUTCDATETIME())
                       THEN 1 ELSE 0 END) AS nextWeek
            FROM dbo.event e WHERE 1 = 1{scope}""",
        day_start, day_start, *params,
    )
    return {k: v or 0 for k, v in counts.items()}


@router.get('')
def list_events(request: Request, to: str | None = None, status: EventStatus | None = None,
                type: str | None = None, search: str | None = None,
                user: CurrentUser = Depends(require('events.view'))) -> dict:
    """Every event starting between `from` and `to` (India dates, both included), earliest first."""
    try:
        date_from = date.fromisoformat(request.query_params.get('from') or '')
        date_to = date.fromisoformat(to or '')
    except ValueError:
        raise invalid('from and to are required, as YYYY-MM-DD')
    if date_to < date_from or (date_to - date_from).days > MAX_RANGE_DAYS:
        raise invalid(f'Choose a range of at most {MAX_RANGE_DAYS} days')
    where = ['e.starts_at >= ?', 'e.starts_at < ?']
    params: list = [_utc(datetime.combine(date_from, datetime.min.time())),
                    _utc(datetime.combine(date_to + timedelta(days=1), datetime.min.time()))]
    if status:
        where.append('e.status = ?')
        params.append(status)
    if type:
        where.append('e.event_type = ?')
        params.append(type)
    if search and search.strip():
        needle = f'%{search.strip()}%'
        where.append('(e.title LIKE ? OR e.venue LIKE ? OR e.inviter_name LIKE ? OR e.inviter_org LIKE ? '
                     'OR g.name_en LIKE ? OR g.name_mr LIKE ?)')
        params += [needle] * 6
    scope, scope_params = _scope(user)
    rows = query(f'SELECT TOP 1000 {_COLUMNS} {_FROM} WHERE {" AND ".join(where)}{scope} '
                 'ORDER BY e.starts_at, e.event_id', *params, *scope_params)
    return {'items': _with_mobiles(rows, user, request, f'{date_from}..{date_to}')}


@router.get('/{event_id}')
def get_event(event_id: int, request: Request, user: CurrentUser = Depends(require('events.view'))) -> dict:
    scope, params = _scope(user)
    row = query_one(f'SELECT {_COLUMNS} {_FROM} WHERE e.event_id = ?{scope}', event_id, *params)
    if row is None:
        raise not_found(f'Event {event_id} not found')
    return _with_mobiles([row], user, request, str(event_id))[0]


@router.post('', status_code=201)
def create_event(body: EventIn, request: Request, user: CurrentUser = Depends(require('events.manage'))) -> dict:
    values = _checked(body, user)
    starts = values[2]
    with transaction() as cur:
        cur.execute("""INSERT INTO dbo.event (event_type, title, starts_at, ends_at, venue, geo_code, status,
                                              remind_minutes, inviter_name, inviter_org, inviter_mobile, mobile_hash,
                                              mobile_last4, invited_on, notes, created_by)
                       OUTPUT INSERTED.event_id VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    *values, user.code)
        event_id = cur.fetchone()[0]
        audit('INSERT', 'event', str(event_id), user.code, request, f'type={body.type}; status={body.status}', cur=cur)
        if body.status in ('INVITED', 'ACCEPTED'):
            invited = body.status == 'INVITED'
            notify(cur, 'INVITE_NEW' if invited else 'EVENT_ADDED',
                   f"{'New invitation' if invited else 'Event added'}: {body.title}",
                   _detail(_when(starts), body.venue, f'from {body.inviterName}' if body.inviterName else None),
                   _day_link(event_id, starts), event_id, body.geoId, user.code)
    return {'id': event_id}


@router.put('/{event_id}')
def update_event(event_id: int, body: EventIn, request: Request,
                 user: CurrentUser = Depends(require('events.manage'))) -> dict:
    before = _row(event_id, user)
    values = _checked(body, user, keep_mobile_of=event_id)
    starts = values[2]
    with transaction() as cur:
        cur.execute("""UPDATE dbo.event SET event_type = ?, title = ?, starts_at = ?, ends_at = ?, venue = ?,
                         geo_code = ?, status = ?, remind_minutes = ?, inviter_name = ?, inviter_org = ?,
                         inviter_mobile = ?, mobile_hash = ?, mobile_last4 = ?, invited_on = ?, notes = ?,
                         updated_at = SYSUTCDATETIME()
                       WHERE event_id = ?""", *values, event_id)
        audit('UPDATE', 'event', str(event_id), user.code, request,
              'type, title, times, venue, place, status, reminder, inviter, notes', cur=cur)
        _notify_change(cur, event_id, before, body.title, body.status, starts, body.venue, body.geoId, user)
    return {'id': event_id}


@router.patch('/{event_id}/status')
def set_status(event_id: int, body: StatusIn, request: Request,
               user: CurrentUser = Depends(require('events.manage'))) -> dict:
    before = _row(event_id, user)
    if before['status'] != body.status:
        with transaction() as cur:
            cur.execute('UPDATE dbo.event SET status = ?, updated_at = SYSUTCDATETIME() WHERE event_id = ?',
                        body.status, event_id)
            audit('UPDATE', 'event', str(event_id), user.code, request,
                  f"status {before['status']} → {body.status}", cur=cur)
            _notify_change(cur, event_id, before, before['title'], body.status, _naive(before['starts_at']),
                           before['venue'], before['geo_code'], user)
    return {'id': event_id, 'status': body.status}


@router.delete('/{event_id}', status_code=204)
def delete_event(event_id: int, request: Request, user: CurrentUser = Depends(require('events.manage'))) -> None:
    _row(event_id, user)
    with transaction() as cur:
        cur.execute('DELETE FROM dbo.event WHERE event_id = ?', event_id)
        audit('DELETE', 'event', str(event_id), user.code, request, cur=cur)


def _naive(iso: str) -> datetime:
    return datetime.fromisoformat(iso.rstrip('Z'))


def _detail(*parts: str | None) -> str:
    return ' · '.join(p for p in parts if p)


def _notify_change(cur, event_id: int, before: dict, title: str, status: str, starts: datetime, venue: str | None,
                   geo: str | None, user: CurrentUser) -> None:
    """Tell the office when an event is cancelled, accepted or declined, or moved to another time or venue."""
    link = _day_link(event_id, starts)
    if status != before['status'] and status in ('CANCELLED', 'ACCEPTED', 'DECLINED'):
        kind = {'CANCELLED': 'CANCELLED', 'ACCEPTED': 'ACCEPTED', 'DECLINED': 'DECLINED'}[status]
        notify(cur, kind, f'{STATUS_TEXT[status]}: {title}', _detail(_when(starts), venue), link, event_id, geo,
               user.code)
    elif status in ('INVITED', 'ACCEPTED') and (starts != _naive(before['starts_at']) or venue != before['venue']):
        notify(cur, 'CHANGED', f'Changed: {title}', _detail(f'Now {_when(starts)}', venue), link, event_id, geo,
               user.code)
