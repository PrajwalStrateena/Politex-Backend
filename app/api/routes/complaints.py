"""
Grievance tracking.

GET    /api/complaints/meta                        statuses, allowed moves, sources, consent options, privacy notice
GET    /api/complaints                             list: page, pageSize, sort, search, filter.<field>, overdue, from, to
POST   /api/complaints                             register a complaint (409 DUPLICATE unless force=true)
GET    /api/complaints/{ticket}                    detail with timeline, attachments and the allowed next statuses
PATCH  /api/complaints/{ticket}                    edit details, priority or assignment
POST   /api/complaints/{ticket}/status             move to another status (only allowed moves)
POST   /api/complaints/{ticket}/events             add a note, follow-up or call to the timeline
POST   /api/complaints/{ticket}/attachments        upload a photo or PDF (multipart, field "file")
GET    /api/complaints/{ticket}/attachments/{id}   download it
GET    /api/complaints/{ticket}/contact            full mobile and address (pii.reveal; every call is audited)

Permissions: grievances.view to read, grievances.assign to register, edit, forward and log follow-ups,
grievances.close to resolve, close or mark out of scope. Users with a geo_scope (field staff) see only
complaints in that place and the places under it. Mobile numbers and addresses are always masked in
responses; the contact endpoint is the only way to read them in full.

Times are stored in UTC. A receivedAt without a timezone is read as India time (IST).
"""

import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import pyodbc
from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from app.core.auth import CurrentUser, audit, current_user, require
from app.core.config import get_settings
from app.core.db import query, query_one, rows_of, sql_error_number, transaction
from app.core.tenancy import current_tenant
from app.core.errors import ApiProblem, invalid, not_found
from app.services import pii
from app.services import processors
from app.services.language import detect_language

router = APIRouter(prefix='/complaints', tags=['complaints'])

IST = timezone(timedelta(hours=5, minutes=30))
ConsentBasis = Literal['CONSENT', 'VERBAL_CONSENT', 'NO_PERSONAL_DATA', 'OFFICE_DEFAULT']
CONSENT_OPTIONS = [
    {'value': 'OFFICE_DEFAULT', 'label': 'Consent taken by default (office policy)'},
    {'value': 'CONSENT', 'label': 'Citizen read the notice and agreed'},
    {'value': 'VERBAL_CONSENT', 'label': 'Notice read out; citizen agreed verbally'},
    {'value': 'NO_PERSONAL_DATA', 'label': 'No personal details recorded (anonymous)'},
]
NOTE_TYPES = Literal['NOTE', 'FOLLOW_UP', 'CALL']
ALLOWED_FILES = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp', 'application/pdf': '.pdf'}
DUPLICATE_WINDOW_DAYS = 30
# "Resolved" for counts and filters: Resolved or Closed, dated by when it was resolved (or closed)
RESOLVED_STATUSES = "('RESOLVED', 'CLOSED')"
RESOLVED_ON = 'COALESCE(resolved_at, closed_at)'


def _utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    if value.tzinfo is None:
        value = value.replace(tzinfo=IST)
    return value.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)


def _blank(value: str | None) -> str | None:
    value = (value or '').strip()
    return value or None


# ------------------------------------------------------------------ models

class ComplaintIn(BaseModel):
    categoryId: str = Field(min_length=1)
    departmentId: str | None = None
    priorityId: str | None = None
    geoId: str = Field(min_length=1, description='Village or ward the complaint is about')
    locationText: str | None = Field(default=None, max_length=300)
    sourceChannel: str = 'WALK_IN'
    languageCode: str | None = None
    citizenName: str | None = Field(default=None, max_length=120)
    citizenMobile: str | None = Field(default=None, max_length=20)
    citizenAddress: str | None = Field(default=None, max_length=300)
    description: str = Field(min_length=10, max_length=2000)
    receivedAt: datetime | None = None
    # Consent to handle the complaint (P01): required when a name, mobile or address is recorded. The two opt-ins
    # are separate and optional: status updates by SMS / WhatsApp, and news from the MLA office.
    consentBasis: ConsentBasis | None = None
    consentUpdates: bool | None = None
    consentNewsletter: bool | None = None
    assignedUser: str | None = None
    assignedCadre: str | None = None
    deptReferenceNo: str | None = Field(default=None, max_length=60)
    force: bool = False
    # The AI triage suggestion the form used, if any: its outcome is recorded when the complaint is saved (P04)
    aiSuggestionId: int | None = None

    @field_validator('description')
    @classmethod
    def _trim(cls, v: str) -> str:
        if len(v.strip()) < 10:
            raise ValueError('Describe the complaint in at least 10 characters')
        return v.strip()


class ComplaintPatch(BaseModel):
    categoryId: str | None = None
    departmentId: str | None = None
    priorityId: str | None = None
    geoId: str | None = None
    locationText: str | None = Field(default=None, max_length=300)
    sourceChannel: str | None = None
    languageCode: str | None = None
    citizenName: str | None = Field(default=None, max_length=120)
    citizenMobile: str | None = Field(default=None, max_length=20)
    citizenAddress: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, min_length=10, max_length=2000)
    receivedAt: datetime | None = None
    assignedUser: str | None = None
    assignedCadre: str | None = None
    deptReferenceNo: str | None = Field(default=None, max_length=60)
    # A citizen can change their mind about updates and news at any time
    consentUpdates: bool | None = None
    consentNewsletter: bool | None = None


class StatusChange(BaseModel):
    toStatus: str
    note: str | None = Field(default=None, max_length=1000)


class EventIn(BaseModel):
    type: NOTE_TYPES = 'NOTE'
    note: str = Field(min_length=1, max_length=1000)


# ------------------------------------------------------------------ helpers

def _in_scope(user: CurrentUser | None, geo_code: str | None) -> bool:
    if user is None or not user.geo_scope:
        return True
    return bool(geo_code) and query_one('SELECT 1 AS ok FROM dbo.fn_geo_descendants(?) WHERE code = ?',
                                        user.geo_scope, geo_code) is not None


def _complaint_id(ticket: str, user: CurrentUser | None = None) -> int:
    row = query_one('SELECT complaint_id, geo_code FROM dbo.complaint WHERE ticket_no = ?', ticket)
    # Outside the user's area looks the same as not existing
    if row is None or not _in_scope(user, row['geo_code']):
        raise not_found(f'Complaint {ticket} not found')
    return row['complaint_id']


def _mask_mobile(mobile: str | None) -> str | None:
    return None if not mobile else '******' + mobile[-4:]


def pii_mobile(raw: str | None) -> str | None:
    """A 10-digit mobile from free text (+91, spaces, Marathi digits), or None; no database call."""
    from app.services.cleaning import clean_mobile
    return clean_mobile(raw)


def _clean_mobile(raw: str | None) -> str | None:
    raw = _blank(raw)
    if raw is None:
        return None
    cleaned = query_one('SELECT dbo.fn_clean_mobile(?) AS m', raw)['m']
    if cleaned is None:
        raise invalid('Enter a valid 10-digit mobile number', [{'field': 'citizenMobile', 'message': 'Invalid mobile'}])
    return cleaned


def _check_refs(data: dict) -> None:
    """Friendly 422s for unknown codes instead of a foreign-key error."""
    checks = [
        ('categoryId', 'complaint_category', 'complaint category'),
        ('departmentId', 'department', 'government office'),
        ('priorityId', 'priority', 'priority'),
        ('geoId', 'geo_node', 'village or ward'),
        ('sourceChannel', 'source_channel', 'source'),
        ('languageCode', 'language', 'language'),
        ('assignedUser', 'app_user', 'staff member'),
        ('assignedCadre', 'cadre', 'karyakarta'),
    ]
    for field, table, label in checks:
        value = data.get(field)
        if value and query_one(f'SELECT 1 AS ok FROM dbo.{table} WHERE code = ?', value) is None:
            raise invalid(f'Unknown {label} "{value}"', [{'field': field, 'message': f'Unknown {label}'}])


def _display_name(table: str, code: str | None) -> str | None:
    if not code:
        return None
    column = 'full_name' if table in ('app_user', 'cadre') else 'name_en'
    row = query_one(f'SELECT {column} AS n FROM dbo.{table} WHERE code = ?', code)
    return row['n'] if row else code


# ------------------------------------------------------------------ meta

@router.get('/meta')
def meta() -> dict:
    settings = {r['setting_key']: r['setting_value'] for r in query(
        "SELECT setting_key, setting_value FROM dbo.app_setting WHERE setting_key LIKE 'privacy_notice%'")}
    statuses = query("""SELECT code, name_en AS name, name_mr AS nameMr, sort_order AS [order], is_open AS isOpen,
                               is_final AS isFinal FROM dbo.complaint_status WHERE active = 1 ORDER BY sort_order""")
    transitions = query('SELECT from_status AS [from], to_status AS [to] FROM dbo.complaint_status_transition')
    sources = query('SELECT code AS value, name_en AS label FROM dbo.source_channel WHERE active = 1 ORDER BY name_en')
    categories = query("""SELECT code AS value, name_en AS label, name_mr AS labelMr,
                                 default_department AS departmentId, default_priority AS priorityId
                          FROM dbo.complaint_category WHERE active = 1 ORDER BY name_en""")
    return {
        'statuses': statuses,
        'transitions': transitions,
        'sources': sources,
        'categories': categories,
        'consentOptions': CONSENT_OPTIONS,
        # Who processes citizens' data for the office, shown with the notice (P03)
        'processors': processors.public_list(),
        'notice': {
            'version': settings.get('privacy_notice_version'),
            'mr': settings.get('privacy_notice_mr'),
            'en': settings.get('privacy_notice_en'),
        },
    }


# ------------------------------------------------------------------ list

_SORTS = {
    'receivedAt': 'received_at', 'dueAt': 'due_at', 'ticketNo': 'complaint_id', 'priority': 'priority_level',
    'status': 'status_code', 'ward': 'ward_name', 'category': 'category_name', 'updatedAt': 'updated_at',
}
_FILTERS = {
    'status': 'status_code', 'priority': 'priority_code', 'category': 'category_code',
    'department': 'department_code', 'ward': 'ward_code', 'geo': 'geo_code', 'source': 'source_channel',
    'assignedUser': 'assigned_user', 'assignedCadre': 'assigned_cadre',
}

_LIST_COLUMNS = """
  complaint_id AS id, ticket_no AS ticketNo, received_at AS receivedAt, due_at AS dueAt,
  status_code AS status, status_name AS statusName, is_open AS isOpen, is_overdue AS isOverdue,
  priority_code AS priority, priority_name AS priorityName, priority_level AS priorityLevel,
  category_code AS category, category_name AS categoryName, department_code AS department,
  department_name AS departmentName, geo_code AS geo, place_name AS placeName, place_name_mr AS placeNameMr,
  ward_code AS ward, ward_name AS wardName, source_channel AS source, citizen_name AS citizenName,
  CASE WHEN citizen_mobile_last4 IS NULL THEN NULL ELSE '******' + citizen_mobile_last4 END AS citizenMobileMasked,
  LEFT(description, 160) AS summary, assigned_user AS assignedUser, assigned_user_name AS assignedUserName,
  assigned_cadre AS assignedCadre, assigned_cadre_name AS assignedCadreName, updated_at AS updatedAt
"""


@router.get('')
def list_complaints(request: Request, page: int = 0, pageSize: int = 25, sort: str = '-receivedAt',
                    search: str | None = None, overdue: bool | None = None, open: bool | None = None,
                    to: str | None = None, resolvedFrom: str | None = None, resolvedTo: str | None = None,
                    user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    """`from` and `to` are dates (YYYY-MM-DD) in India time; `from` is read from the query string directly.
    `resolvedFrom` / `resolvedTo` keep only Resolved or Closed complaints resolved in that range (the
    dashboard's "Resolved this week" uses the same rule, so its number equals the rows listed)."""
    where, params = ['1 = 1'], []
    if user.geo_scope:
        where.append('geo_code IN (SELECT code FROM dbo.fn_geo_descendants(?))')
        params.append(user.geo_scope)
    for key, value in request.query_params.items():
        if key.startswith('filter.') and value:
            column = _FILTERS.get(key[len('filter.'):])
            if column is None:
                raise invalid(f'Unknown filter "{key}"')
            where.append(f'{column} = ?')
            params.append(value)
    if search and search.strip():
        needle = f'%{search.strip()}%'
        # Searching by mobile number would reveal it, so only roles that may see numbers can. Numbers are
        # encrypted: a full number is found through its hash, 4 digits through the last 4 (no partial match)
        mobile, mobile_param = '', None
        if user.can('pii.reveal'):
            digits = re.sub(r'\D', '', search.translate(str.maketrans('०१२३४५६७८९', '0123456789')))
            full = pii_mobile(search)
            if full:
                mobile, mobile_param = 'OR citizen_mobile_hash = ? ', pii.mobile_hash(full)
            elif len(digits) == 4:
                mobile, mobile_param = 'OR citizen_mobile_last4 = ? ', digits
        where.append(f'(ticket_no LIKE ? OR citizen_name LIKE ? {mobile}OR description LIKE ? '
                     'OR place_name LIKE ? OR place_name_mr LIKE ?)')
        params += [needle, needle] + ([mobile_param] if mobile else []) + [needle] * 3
    if overdue:
        where.append('is_overdue = 1')
    if open is not None:
        where.append('is_open = ?')
        params.append(1 if open else 0)
    date_from = request.query_params.get('from')
    if date_from:
        where.append('received_at >= ?')
        params.append(_utc(datetime.fromisoformat(date_from)))
    if to:
        where.append('received_at < ?')
        params.append(_utc(datetime.fromisoformat(to) + timedelta(days=1)))
    if resolvedFrom or resolvedTo:
        where.append(f"status_code IN {RESOLVED_STATUSES}")
    if resolvedFrom:
        where.append(f'{RESOLVED_ON} >= ?')
        params.append(_utc(datetime.fromisoformat(resolvedFrom)))
    if resolvedTo:
        where.append(f'{RESOLVED_ON} < ?')
        params.append(_utc(datetime.fromisoformat(resolvedTo) + timedelta(days=1)))

    field = sort.lstrip('-')
    column = _SORTS.get(field)
    if column is None:
        raise invalid(f'Cannot sort by "{field}"')
    direction = 'DESC' if sort.startswith('-') else 'ASC'
    page, pageSize = max(page, 0), min(max(pageSize, 1), 200)
    clause = ' AND '.join(where)

    total = query_one(f'SELECT COUNT(*) AS n FROM dbo.vw_complaint_list WHERE {clause}', *params)['n']
    items = query(
        f'SELECT {_LIST_COLUMNS} FROM dbo.vw_complaint_list WHERE {clause} '
        f'ORDER BY {column} {direction}, complaint_id DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY',
        *params, page * pageSize, pageSize,
    )
    return {'items': items, 'page': page, 'pageSize': pageSize, 'total': total}


# ------------------------------------------------------------------ detail

def _detail(ticket: str) -> dict:
    """One complaint. Mobile and address are masked; see /contact."""
    row = query_one(
        f"""SELECT v.*, c.citizen_mobile AS citizenMobile, c.citizen_address AS citizenAddress,
                   c.location_text AS locationText, c.language_code AS language,
                   c.dept_reference_no AS deptReferenceNo, c.consent_basis AS consentBasis,
                   c.consent_at AS consentAt, c.notice_version AS noticeVersion,
                   c.consent_updates AS consentUpdates, c.consent_newsletter AS consentNewsletter,
                   c.description AS description, c.description_clean AS descriptionClean,
                   c.resolved_at AS resolvedAt, c.closed_at AS closedAt, c.resolution_remarks AS resolutionRemarks,
                   c.created_at AS createdAt, sc.name_en AS sourceName
            FROM (SELECT {_LIST_COLUMNS} FROM dbo.vw_complaint_list WHERE ticket_no = ?) v
            JOIN dbo.complaint c ON c.complaint_id = v.id
            JOIN dbo.source_channel sc ON sc.code = c.source_channel""",
        ticket,
    )
    if row is None:
        raise not_found(f'Complaint {ticket} not found')
    row['hasContact'] = bool(row['citizenMobile'] or row['citizenAddress'])
    row['citizenMobile'] = row['citizenMobileMasked']
    row['citizenAddress'] = None
    row['timeline'] = query(
        """SELECT e.event_id AS id, e.event_type AS type, e.from_status AS fromStatus, e.to_status AS toStatus,
                  fs.name_en AS fromStatusName, ts.name_en AS toStatusName, e.note,
                  e.created_by AS createdBy, u.full_name AS createdByName, e.created_at AS createdAt
           FROM dbo.complaint_event e
           LEFT JOIN dbo.complaint_status fs ON fs.code = e.from_status
           LEFT JOIN dbo.complaint_status ts ON ts.code = e.to_status
           LEFT JOIN dbo.app_user u ON u.code = e.created_by
           WHERE e.complaint_id = ? ORDER BY e.created_at DESC, e.event_id DESC""",
        row['id'],
    )
    row['attachments'] = query(
        """SELECT attachment_id AS id, file_name AS fileName, content_type AS contentType,
                  size_bytes AS sizeBytes, uploaded_at AS uploadedAt
           FROM dbo.complaint_attachment WHERE complaint_id = ? ORDER BY uploaded_at DESC""",
        row['id'],
    )
    row['nextStatuses'] = query(
        """SELECT t.to_status AS code, s.name_en AS name, s.is_open AS isOpen
           FROM dbo.complaint_status_transition t JOIN dbo.complaint_status s ON s.code = t.to_status
           WHERE t.from_status = ? ORDER BY s.sort_order""",
        row['status'],
    )
    return row


@router.get('/{ticket}')
def get_complaint(ticket: str, user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    _complaint_id(ticket, user)
    return _detail(ticket)


@router.get('/{ticket}/contact')
def get_contact(ticket: str, request: Request, user: CurrentUser = Depends(require('pii.reveal'))) -> dict:
    complaint_id = _complaint_id(ticket, user)
    row = query_one('SELECT citizen_name AS name, citizen_mobile AS mobile, citizen_address AS address '
                    'FROM dbo.complaint WHERE complaint_id = ?', complaint_id)
    audit('REVEAL', 'complaint', ticket, user.code, request, 'citizen mobile and address')
    return {**row, 'mobile': pii.decrypt(row['mobile']), 'address': pii.decrypt(row['address'])}


# ------------------------------------------------------------------ create

@router.post('', status_code=201)
def create_complaint(body: ComplaintIn, request: Request,
                     user: CurrentUser = Depends(require('grievances.assign'))) -> dict:
    data = body.model_dump()
    for key in ('departmentId', 'priorityId', 'locationText', 'languageCode', 'citizenName', 'citizenAddress',
                'assignedUser', 'assignedCadre', 'deptReferenceNo'):
        data[key] = _blank(data[key])
    # Not picked on the form: tag MR / HI / EN from the text (Marathi typed in English letters counts as MR)
    data['languageCode'] = data['languageCode'] or detect_language(data['description']).code
    _check_refs(data)
    if not _in_scope(user, data['geoId']):
        raise ApiProblem(403, 'FORBIDDEN', 'This village or ward is outside your area.')

    category = query_one('SELECT default_department AS d, default_priority AS p FROM dbo.complaint_category '
                         'WHERE code = ?', data['categoryId'])
    department = data['departmentId'] or category['d']
    priority = data['priorityId'] or category['p']
    mobile = _clean_mobile(data['citizenMobile'])

    personal = bool(data['citizenName'] or mobile or data['citizenAddress'])
    if data['consentBasis'] == 'NO_PERSONAL_DATA' and personal:
        raise invalid('Anonymous complaints cannot store a name, mobile number or address. '
                      'Clear them, or record the citizen\'s consent.',
                      [{'field': 'consentBasis', 'message': 'Conflicts with personal details'}])
    # The citizen's name and mobile are required: a resolved complaint goes to Super Data, which is for calling
    # the people helped. Consent is taken by default (office decision, 28 Dec 2026; migration 031): recorded as
    # OFFICE_DEFAULT with updates and office news on, unless another client sends a consent of its own.
    missing = [{'field': f, 'message': 'Required'} for f, v in (('citizenName', data['citizenName']),
                                                                ('citizenMobile', mobile)) if not v]
    if missing:
        raise invalid("Enter the citizen's name and 10-digit mobile number", missing)
    data['consentBasis'] = data['consentBasis'] or 'OFFICE_DEFAULT'
    for key in ('consentUpdates', 'consentNewsletter'):
        if data[key] is None:
            data[key] = True

    received = _utc(data['receivedAt'])
    if received > _utc(None) + timedelta(minutes=5):
        raise invalid('Date received cannot be in the future', [{'field': 'receivedAt', 'message': 'In the future'}])

    # Same person, same category, still open, last 30 days → probably the same complaint
    if mobile and not data['force']:
        dup = query_one(
            """SELECT TOP 1 c.ticket_no AS ticketNo, c.received_at AS receivedAt
               FROM dbo.complaint c JOIN dbo.complaint_status s ON s.code = c.status_code AND s.is_open = 1
               WHERE c.citizen_mobile_hash = ? AND c.category_code = ? AND c.received_at >= DATEADD(DAY, ?, ?)
               ORDER BY c.received_at DESC""",
            pii.mobile_hash(mobile), data['categoryId'], -DUPLICATE_WINDOW_DAYS, received,
        )
        if dup:
            raise ApiProblem(409, 'DUPLICATE',
                             f'{dup["ticketNo"]} is already open for this mobile number and category. '
                             'Add a note to it, or save anyway as a new complaint.', dup)

    notice = query_one("SELECT setting_value AS v FROM dbo.app_setting WHERE setting_key = 'privacy_notice_version'")
    clean = query_one('SELECT dbo.fn_clean_indic_text(?) AS t', data['description'])['t']
    sealed_mobile, mobile_hash, last4 = pii.mobile_columns(mobile)
    with transaction() as cur:
        cur.execute(
            """SET NOCOUNT ON;
               INSERT INTO dbo.complaint (category_code, department_code, priority_code, geo_code, location_text,
                 source_channel, language_code, citizen_name, citizen_mobile, citizen_mobile_hash,
                 citizen_mobile_last4, citizen_address, description, received_at, assigned_user, assigned_cadre,
                 dept_reference_no, consent_basis, consent_at, notice_version, consent_updates, consent_newsletter,
                 consent_taken_by, dedupe_hash, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                       CASE WHEN ? IS NULL THEN NULL ELSE SYSUTCDATETIME() END, ?, ?, ?, ?, ?, ?);
               SELECT ticket_no AS ticketNo, complaint_id AS id FROM dbo.complaint
               WHERE complaint_id = SCOPE_IDENTITY();""",
            data['categoryId'], department, priority, data['geoId'], data['locationText'], data['sourceChannel'],
            data['languageCode'], data['citizenName'], sealed_mobile, mobile_hash, last4,
            pii.encrypt(data['citizenAddress']), data['description'],
            received, data['assignedUser'], data['assignedCadre'], data['deptReferenceNo'], data['consentBasis'],
            data['consentBasis'], notice['v'] if notice and data['consentBasis'] else None,
            data['consentUpdates'], data['consentNewsletter'], user.code if data['consentBasis'] else None,
            pii.dedupe_hash(mobile, data['categoryId'], clean), user.code,
        )
        while cur.description is None:
            cur.nextset()
        saved = rows_of(cur)[0]
        if data['assignedUser'] or data['assignedCadre']:
            who = ' and '.join(n for n in (_display_name('app_user', data['assignedUser']),
                                           _display_name('cadre', data['assignedCadre'])) if n)
            cur.execute("INSERT INTO dbo.complaint_event (complaint_id, event_type, note, created_at, created_by) "
                        "VALUES (?, 'ASSIGNED', ?, ?, ?)", saved['id'], f'Assigned to {who}', received, user.code)
        audit('INSERT', 'complaint', saved['ticketNo'], user.code, request, f'Registered ({data["sourceChannel"]})',
              cur=cur)
        if data['aiSuggestionId']:
            from app.services.ai_suggestions import settle_triage
            settle_triage(cur, data['aiSuggestionId'], saved['ticketNo'], data['categoryId'], priority, user, request)
    return _detail(saved['ticketNo'])


# ------------------------------------------------------------------ edit

_PATCH_COLUMNS = {
    'categoryId': 'category_code', 'departmentId': 'department_code', 'priorityId': 'priority_code',
    'geoId': 'geo_code', 'locationText': 'location_text', 'sourceChannel': 'source_channel',
    'languageCode': 'language_code', 'citizenName': 'citizen_name', 'citizenMobile': 'citizen_mobile',
    'citizenAddress': 'citizen_address', 'description': 'description', 'receivedAt': 'received_at',
    'assignedUser': 'assigned_user', 'assignedCadre': 'assigned_cadre', 'deptReferenceNo': 'dept_reference_no',
    'consentUpdates': 'consent_updates', 'consentNewsletter': 'consent_newsletter',
}
_LABELS = {
    'categoryId': 'category', 'departmentId': 'office', 'priorityId': 'priority', 'geoId': 'village/ward',
    'locationText': 'place as written', 'sourceChannel': 'source', 'languageCode': 'language',
    'citizenName': 'citizen name', 'citizenMobile': 'mobile', 'citizenAddress': 'address',
    'description': 'complaint text', 'receivedAt': 'date received', 'deptReferenceNo': 'office reference no.',
    'consentUpdates': 'consent to updates', 'consentNewsletter': 'consent to news',
}


@router.patch('/{ticket}')
def update_complaint(ticket: str, body: ComplaintPatch, request: Request,
                     user: CurrentUser = Depends(require('grievances.assign'))) -> dict:
    complaint_id = _complaint_id(ticket, user)
    current = query_one('SELECT * FROM dbo.complaint WHERE complaint_id = ?', complaint_id)
    # Compare with the stored contact details as they read, not as encrypted
    current['citizen_mobile'] = pii.decrypt(current['citizen_mobile'])
    current['citizen_address'] = pii.decrypt(current['citizen_address'])
    changes = body.model_dump(exclude_unset=True)
    # The screen only ever sees the masked number: a masked value means "unchanged"
    if '*' in (changes.get('citizenMobile') or ''):
        changes.pop('citizenMobile')
    for key, value in list(changes.items()):
        if isinstance(value, str):
            changes[key] = value.strip() or None
    if 'citizenMobile' in changes:
        changes['citizenMobile'] = _clean_mobile(changes['citizenMobile'])
    if 'receivedAt' in changes:
        changes['receivedAt'] = _utc(changes['receivedAt'])
    for required in ('categoryId', 'departmentId', 'priorityId', 'geoId', 'sourceChannel', 'description'):
        if required in changes and not changes[required]:
            raise invalid(f'{_LABELS[required].capitalize()} cannot be empty', [{'field': required, 'message': 'Required'}])
    _check_refs(changes)
    if 'geoId' in changes and not _in_scope(user, changes['geoId']):
        raise ApiProblem(403, 'FORBIDDEN', 'This village or ward is outside your area.')
    # Name and mobile cannot be removed: resolved complaints go to Super Data for calls
    cleared = [{'field': k, 'message': 'Required'} for k in ('citizenName', 'citizenMobile')
               if k in changes and not changes[k]]
    if cleared:
        raise invalid("The citizen's name and mobile number cannot be left empty", cleared)
    if current['consent_basis'] in (None, 'NO_PERSONAL_DATA') and any(
            changes.get(k) for k in ('consentUpdates', 'consentNewsletter')):
        raise invalid("Record the citizen's consent to handle the complaint before their consent to updates or news.")

    changed = {k: v for k, v in changes.items() if current[_PATCH_COLUMNS[k]] != v}
    if not changed:
        return _detail(ticket)

    stored = dict(changed)
    sets, params = [], []
    if 'citizenMobile' in stored:
        sealed, digest, last4 = pii.mobile_columns(stored.pop('citizenMobile'))
        sets += ['citizen_mobile = ?', 'citizen_mobile_hash = ?', 'citizen_mobile_last4 = ?']
        params += [sealed, digest, last4]
    if 'citizenAddress' in stored:
        stored['citizenAddress'] = pii.encrypt(stored['citizenAddress'])
    sets += [f'{_PATCH_COLUMNS[k]} = ?' for k in stored] + ['updated_at = SYSUTCDATETIME()']
    params += list(stored.values())
    if 'description' in changed:
        sets.append('description_clean = dbo.fn_clean_indic_text(?)')
        params.append(changed['description'])
    with transaction() as cur:
        cur.execute(f'UPDATE dbo.complaint SET {", ".join(sets)} WHERE complaint_id = ?', *params, complaint_id)
        if 'priorityId' in changed or 'receivedAt' in changed:
            # New SLA: due date = date received + the priority's SLA hours
            cur.execute("""UPDATE c SET due_at = DATEADD(HOUR, p.sla_hours, c.received_at)
                           FROM dbo.complaint c JOIN dbo.priority p ON p.code = c.priority_code
                           WHERE c.complaint_id = ?""", complaint_id)
        if 'assignedUser' in changed or 'assignedCadre' in changed:
            assignee = changed.get('assignedUser', current['assigned_user'])
            cadre = changed.get('assignedCadre', current['assigned_cadre'])
            who = ' and '.join(n for n in (_display_name('app_user', assignee), _display_name('cadre', cadre)) if n)
            cur.execute("INSERT INTO dbo.complaint_event (complaint_id, event_type, note, created_by) "
                        "VALUES (?, 'ASSIGNED', ?, ?)", complaint_id, f'Assigned to {who}' if who else 'Unassigned',
                        user.code)
        edited = [_LABELS[k] for k in changed if k in _LABELS]
        if edited:
            cur.execute("INSERT INTO dbo.complaint_event (complaint_id, event_type, note, created_by) "
                        "VALUES (?, 'UPDATED', ?, ?)", complaint_id, 'Changed ' + ', '.join(edited), user.code)
        # Which fields changed, never their values (the audit log must not become a copy of citizen data)
        audit('UPDATE', 'complaint', ticket, user.code, request,
              'Changed ' + ', '.join(_LABELS.get(k, k) for k in changed), cur=cur)
    return _detail(ticket)


# ------------------------------------------------------------------ status and timeline

@router.post('/{ticket}/status')
def change_status(ticket: str, body: StatusChange, request: Request,
                  user: CurrentUser = Depends(current_user)) -> dict:
    complaint_id = _complaint_id(ticket, user)
    note = _blank(body.note)
    final = query_one('SELECT is_open AS isOpen FROM dbo.complaint_status WHERE code = ?', body.toStatus)
    if final is None:
        raise invalid(f'Unknown status "{body.toStatus}"')
    # Forwarding and follow-up need grievances.assign; resolving, closing or rejecting need grievances.close
    needed = 'grievances.assign' if final['isOpen'] else 'grievances.close'
    if not user.can(needed):
        audit('DENIED', 'permission', needed, user.code, request, request.url.path[:300])
        raise ApiProblem(403, 'FORBIDDEN', 'Your role does not allow this status change.', {'missing': [needed]})
    if not final['isOpen'] and not note:
        raise invalid('Add a remark saying how the complaint was resolved or closed',
                      [{'field': 'note', 'message': 'Required when resolving or closing'}])
    try:
        with transaction() as cur:
            cur.execute('EXEC dbo.usp_complaint_change_status @complaint_id = ?, @to_status = ?, '
                        '@user_code = ?, @note = ?', complaint_id, body.toStatus, user.code, note)
            audit('UPDATE', 'complaint', ticket, user.code, request, f'Status → {body.toStatus}', cur=cur)
    except pyodbc.Error as error:
        if sql_error_number(error) == 50002:
            current = query_one('SELECT s.name_en AS n FROM dbo.complaint c JOIN dbo.complaint_status s '
                                'ON s.code = c.status_code WHERE c.complaint_id = ?', complaint_id)['n']
            raise ApiProblem(409, 'INVALID_TRANSITION',
                             f'A complaint that is "{current}" cannot move to "{body.toStatus}".') from error
        raise
    return _detail(ticket)


@router.post('/{ticket}/events', status_code=201)
def add_event(ticket: str, body: EventIn, request: Request,
              user: CurrentUser = Depends(require('grievances.assign'))) -> dict:
    complaint_id = _complaint_id(ticket, user)
    with transaction() as cur:
        cur.execute('INSERT INTO dbo.complaint_event (complaint_id, event_type, note, created_by) VALUES (?, ?, ?, ?)',
                    complaint_id, body.type, body.note.strip(), user.code)
        cur.execute('UPDATE dbo.complaint SET updated_at = SYSUTCDATETIME() WHERE complaint_id = ?', complaint_id)
        audit('INSERT', 'complaint_event', ticket, user.code, request, f'{body.type} added', cur=cur)
    return _detail(ticket)


# ------------------------------------------------------------------ attachments

def _storage() -> Path:
    path = current_tenant().attachments_dir.resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


@router.post('/{ticket}/attachments', status_code=201)
async def upload_attachment(ticket: str, request: Request, file: UploadFile = File(...),
                            user: CurrentUser = Depends(require('grievances.assign'))) -> dict:
    complaint_id = _complaint_id(ticket, user)
    extension = ALLOWED_FILES.get(file.content_type or '')
    if extension is None:
        raise ApiProblem(415, 'UNSUPPORTED_TYPE', 'Attach a photo (JPG, PNG, WebP) or a PDF.')
    limit = get_settings().max_attachment_mb * 1024 * 1024
    content = await file.read(limit + 1)
    if len(content) > limit:
        raise ApiProblem(413, 'TOO_LARGE', f'Files can be at most {get_settings().max_attachment_mb} MB.')
    if not content:
        raise invalid('The file is empty.')

    # Stored under a random name; the original name is kept only in the database
    folder = _storage() / str(complaint_id)
    folder.mkdir(exist_ok=True)
    stored = folder / f'{uuid.uuid4().hex}{extension}'
    stored.write_bytes(content)
    name = re.sub(r'[\\/:*?"<>|\r\n]+', '_', file.filename or f'attachment{extension}')[:200]
    try:
        with transaction() as cur:
            cur.execute("""INSERT INTO dbo.complaint_attachment (complaint_id, file_name, content_type, size_bytes,
                             storage_path, uploaded_by) VALUES (?, ?, ?, ?, ?, ?)""",
                        complaint_id, name, file.content_type, len(content), str(stored.relative_to(_storage())),
                        user.code)
            cur.execute("INSERT INTO dbo.complaint_event (complaint_id, event_type, note, created_by) "
                        "VALUES (?, 'ATTACHMENT', ?, ?)", complaint_id, f'Attached {name}', user.code)
            audit('INSERT', 'complaint_attachment', ticket, user.code, request,
                  f'{file.content_type}, {len(content):,} bytes', cur=cur)
            cur.execute('UPDATE dbo.complaint SET updated_at = SYSUTCDATETIME() WHERE complaint_id = ?', complaint_id)
    except Exception:
        stored.unlink(missing_ok=True)
        raise
    return _detail(ticket)


@router.get('/{ticket}/attachments/{attachment_id}')
def download_attachment(ticket: str, attachment_id: int, request: Request,
                        user: CurrentUser = Depends(require('grievances.view'))) -> FileResponse:
    complaint_id = _complaint_id(ticket, user)
    row = query_one("""SELECT file_name AS name, content_type AS type, storage_path AS path
                       FROM dbo.complaint_attachment WHERE attachment_id = ? AND complaint_id = ?""",
                    attachment_id, complaint_id)
    if row is None:
        raise not_found('Attachment not found')
    root = _storage()
    path = (root / row['path']).resolve()
    if root not in path.parents or not path.is_file():
        raise not_found('The attachment file is missing on the server')
    # A citizen's letter or photo leaving the system
    audit('EXPORT', 'complaint_attachment', ticket, user.code, request, f'Opened attachment {attachment_id}')
    return FileResponse(path, media_type=row['type'], filename=row['name'])
