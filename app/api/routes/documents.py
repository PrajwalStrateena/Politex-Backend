"""
Document reader: PDFs (voter roll parts, Form 20 result sheets, any table) read into checked data.
The reading itself is in app/services/doc_reader.py.

GET    /documents/config                  document types, which model reads each (local or cloud), prices, elections
POST   /documents                         upload a PDF (file, docType, electionId, doubleCheck): pages, how each will
                                          be read, and the estimated cost; nothing is sent to a model yet
POST   /documents/{id}/read               start reading (all pages not yet read, or the given pages again)
POST   /documents/{id}/stop               stop after the pages being read
GET    /documents, /documents/{id}        history; one document with its pages and the checks
GET    /documents/{id}/records            the records found (filter: check / all), page by page
GET    /documents/{id}/pages/{n}/image    the page as a picture, to compare with the records
PATCH  /documents/{id}/records/{rid}      correct a record, accept it as it is, or leave it out
POST   /documents/{id}/records/accept-all accept every record still to check as read (not those without a serial or name)
POST   /documents/{id}/check              run the checks over the whole document again
POST   /documents/{id}/save               voter roll to campaign.elector, Form 20 to dbo.booth_result
GET    /documents/{id}/export             Excel file of the records
DELETE /documents/{id}                    remove a document that was not saved

Rules:
- Nothing is saved until every flagged record has been looked at (corrected, accepted or left out).
- Voter rolls are campaign data (permission campaign.view): kept in the campaign schema, never joined with
  complaints, Work done, events or Super Data. Their records, like plain tables, are stored encrypted and go to a
  cloud model only when AI_CLOUD_FOR_CITIZEN_DATA=true (a paid plan that does not train on the data).
"""

import asyncio
import contextvars
import io
import json
import uuid
from collections import Counter
from typing import Literal

import pymupdf
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Font
from pydantic import BaseModel, Field

from app.core.auth import CurrentUser, audit, require
from app.core.config import get_settings
from app.core.db import query, query_one, transaction
from app.core.errors import ApiProblem, invalid, not_found
from app.services import doc_reader, pii

router = APIRouter(prefix='/documents', tags=['documents'])

DocType = Literal['VOTER_ROLL', 'FORM20', 'TABLE']
TYPE_NAMES = {'VOTER_ROLL': 'Voter roll (part)', 'FORM20': 'Form 20 (booth-wise result)', 'TABLE': 'Any table'}
_tasks: set[asyncio.Task] = set()


# ------------------------------------------------------------------ helpers

def _batch(batch_id: int, user: CurrentUser) -> dict:
    row = query_one("""SELECT b.batch_id AS id, b.file_name AS fileName, b.doc_type AS docType, b.page_count AS pageCount,
                              b.status, b.election_id AS electionId, b.double_check AS doubleCheck,
                              b.tokens_in AS tokensIn, b.tokens_out AS tokensOut, b.cost_inr AS costInr,
                              b.saved_rows AS savedRows, b.error, b.summary, b.created_at AS createdAt,
                              b.finished_at AS finishedAt, b.saved_at AS savedAt, b.stored_name AS storedName,
                              b.uploaded_by AS uploadedBy, u.full_name AS uploadedByName
                       FROM dbo.doc_batch b LEFT JOIN dbo.app_user u ON u.code = b.uploaded_by
                       WHERE b.batch_id = ?""", batch_id)
    if row is None:
        raise not_found(f'Document {batch_id} not found')
    if row['docType'] == 'VOTER_ROLL' and not user.can('campaign.view'):
        raise ApiProblem(403, 'FORBIDDEN', 'Voter rolls are campaign data; your role does not allow them.')
    row['summary'] = json.loads(row['summary']) if row['summary'] else None
    row['doubleCheck'] = bool(row['doubleCheck'])
    row['reading'] = doc_reader.is_running(batch_id)
    return row


def _public(row: dict) -> dict:
    return {k: v for k, v in row.items() if k != 'storedName'}


def _pages(batch_id: int) -> list[dict]:
    pages = query("""SELECT page_no AS pageNo, route, status, kind, provider, tries, error
                     FROM dbo.doc_page WHERE batch_id = ? ORDER BY page_no""", batch_id)
    return pages


_loop: asyncio.AbstractEventLoop


def bind_loop() -> None:
    """Called at start-up, on the server's event loop: reading tasks are started there."""
    global _loop
    _loop = asyncio.get_running_loop()


def _start(batch_id: int, pages: list[int] | None = None) -> None:
    task = asyncio.create_task(doc_reader.read_batch(batch_id, pages))
    _tasks.add(task)  # keep a reference so the task is not garbage-collected mid-way
    task.add_done_callback(_tasks.discard)


def _editable(row: dict) -> None:
    if row['status'] == 'SAVED':
        raise invalid('This document is already saved. Upload it again to read it afresh.')
    if row['reading']:
        raise invalid('The document is still being read. Wait for it to finish, or stop it.')


# ------------------------------------------------------------------ config and upload

@router.get('/config')
def config(user: CurrentUser = Depends(require('documents.read'))) -> dict:
    s = get_settings()
    types = []
    for code in doc_reader.DOC_TYPES:
        if code == 'VOTER_ROLL' and not user.can('campaign.view'):
            continue
        providers = doc_reader.providers_for(code)
        types.append({'code': code, 'name': TYPE_NAMES[code], 'personal': code in doc_reader.PERSONAL,
                      'provider': providers[0].name if providers else None,
                      'private': bool(providers) and providers[0].private, 'available': bool(providers)})
    elections = query("""SELECT election_id AS id, election_type AS type, year, constituency_name AS name
                         FROM dbo.election ORDER BY year DESC, election_type""")
    return {'types': types, 'elections': elections, 'maxPages': s.doc_max_pages, 'maxMb': s.doc_max_mb,
            'priceInUsdPerM': s.doc_price_in_usd_per_m, 'priceOutUsdPerM': s.doc_price_out_usd_per_m,
            'usdToInr': s.usd_to_inr, 'cloudForPersonal': s.ai_cloud_for_citizen_data}


@router.post('', status_code=201)
async def upload(request: Request, file: UploadFile = File(...), docType: DocType = Form(...),
                 electionId: int | None = Form(None), doubleCheck: bool = Form(False),
                 user: CurrentUser = Depends(require('documents.read'))) -> dict:
    data = await file.read(get_settings().doc_max_mb * 1024 * 1024 + 1)
    return await run_in_threadpool(_store_upload, request, file.filename, data, docType, electionId, doubleCheck,
                                   user)


def _store_upload(request: Request, filename: str | None, data: bytes, docType: str, electionId: int | None,
                  doubleCheck: bool, user: CurrentUser) -> dict:
    s = get_settings()
    if docType == 'VOTER_ROLL' and not user.can('campaign.view'):
        raise ApiProblem(403, 'FORBIDDEN', 'Voter rolls are campaign data; your role does not allow them.')
    if len(data) > s.doc_max_mb * 1024 * 1024:
        raise invalid(f'The file is larger than {s.doc_max_mb} MB. Split it into parts.')
    if not data.startswith(b'%PDF'):
        raise invalid('This is not a PDF file.')
    try:
        doc = pymupdf.open(stream=data, filetype='pdf')
    except Exception as error:
        raise invalid('The PDF could not be opened. It may be damaged or password-protected.') from error
    if doc.needs_pass:
        raise invalid('The PDF is password-protected. Remove the password and upload it again.')
    if doc.page_count > s.doc_max_pages:
        raise invalid(f'The PDF has {doc.page_count} pages; the limit is {s.doc_max_pages}. Split it into parts.')
    if docType == 'FORM20' and electionId is not None and not query_one(
            'SELECT 1 AS x FROM dbo.election WHERE election_id = ?', electionId):
        raise invalid('Unknown election.')
    routes = [doc_reader.page_route(page)[0] for page in doc]
    doc.close()

    stored = f'{uuid.uuid4().hex}.pdf'
    (doc_reader.documents_dir() / stored).write_bytes(data)
    with transaction() as cur:
        cur.execute("""INSERT INTO dbo.doc_batch (file_name, stored_name, doc_type, page_count, election_id,
                                                  double_check, uploaded_by)
                       OUTPUT INSERTED.batch_id VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (filename or 'document.pdf')[:260], stored, docType, len(routes),
                    electionId if docType == 'FORM20' else None, doubleCheck, user.code)
        batch_id = cur.fetchone()[0]
        cur.executemany('INSERT INTO dbo.doc_page (batch_id, page_no, route) VALUES (?, ?, ?)',
                        [(batch_id, n, route) for n, route in enumerate(routes, 1)])
        audit('INSERT', 'doc_batch', str(batch_id), user.code, request,
              f'{docType}, {len(routes)} pages: {filename}', cur=cur)
    return detail(batch_id, user)


# ------------------------------------------------------------------ reading

class ReadIn(BaseModel):
    pages: list[int] | None = Field(None, description='Read these pages again; all unread pages when empty')
    doubleCheck: bool | None = None


@router.post('/{batch_id}/read')
async def read(batch_id: int, request: Request, body: ReadIn = ReadIn(),
               user: CurrentUser = Depends(require('documents.read'))) -> dict:
    # async: the reading task is started on the server's event loop
    return await run_in_threadpool(_prepare_read, batch_id, request, body, user)


def _prepare_read(batch_id: int, request: Request, body: ReadIn, user: CurrentUser) -> dict:
    row = _batch(batch_id, user)
    _editable(row)
    providers = doc_reader.providers_for(row['docType'])
    if not providers:
        raise ApiProblem(503, 'AI_NO_PRIVATE_MODEL' if row['docType'] in doc_reader.PERSONAL else 'AI_UNAVAILABLE',
                         'No AI model is set up to read this document. See Politex-Backend/.env.')
    pages = sorted({n for n in (body.pages or []) if 1 <= n <= row['pageCount']}) or None
    with transaction() as cur:
        if pages:
            cur.execute(f"""UPDATE dbo.doc_page SET status = 'PENDING' WHERE batch_id = ?
                            AND page_no IN ({','.join('?' * len(pages))})""", batch_id, *pages)
        if body.doubleCheck is not None:
            cur.execute('UPDATE dbo.doc_batch SET double_check = ? WHERE batch_id = ?', body.doubleCheck, batch_id)
        cur.execute("UPDATE dbo.doc_batch SET status = 'READING', error = NULL WHERE batch_id = ?", batch_id)
        p = providers[0]
        audit('AI', 'doc_batch', str(batch_id), user.code, request,
              f"read {row['docType']} " + (f'pages {pages}' if pages else 'all unread pages') +
              f" by {p.name} ({p.model}, {'on this computer' if p.private else 'cloud'})", cur=cur)
    # The reading task works for this request's office: run it in a copy of this thread's context
    _loop.call_soon_threadsafe(_start, batch_id, pages, context=contextvars.copy_context())
    return detail(batch_id, user)


@router.post('/{batch_id}/stop')
def stop(batch_id: int, user: CurrentUser = Depends(require('documents.read'))) -> dict:
    _batch(batch_id, user)
    with transaction() as cur:
        cur.execute("UPDATE dbo.doc_batch SET status = 'STOPPED' WHERE batch_id = ? AND status = 'READING'", batch_id)
    return detail(batch_id, user)


# ------------------------------------------------------------------ looking at the result

@router.get('')
def history(user: CurrentUser = Depends(require('documents.read'))) -> list[dict]:
    hide = '' if user.can('campaign.view') else " AND b.doc_type <> 'VOTER_ROLL'"
    return query(f"""SELECT TOP 100 b.batch_id AS id, b.file_name AS fileName, b.doc_type AS docType,
                            b.page_count AS pageCount, b.status, b.cost_inr AS costInr, b.saved_rows AS savedRows,
                            b.created_at AS createdAt, u.full_name AS uploadedByName,
                            (SELECT COUNT(*) FROM dbo.doc_record r WHERE r.batch_id = b.batch_id) AS records,
                            (SELECT COUNT(*) FROM dbo.doc_record r WHERE r.batch_id = b.batch_id
                               AND r.status = 'CHECK') AS toCheck
                     FROM dbo.doc_batch b LEFT JOIN dbo.app_user u ON u.code = b.uploaded_by
                     WHERE 1 = 1{hide} ORDER BY b.batch_id DESC""")


@router.get('/{batch_id}')
def detail(batch_id: int, user: CurrentUser = Depends(require('documents.read'))) -> dict:
    row = _batch(batch_id, user)
    pages = _pages(batch_id)
    routes = {}
    for p in pages:
        routes[p['route']] = routes.get(p['route'], 0) + 1
    unread = Counter(p['route'] for p in pages if p['status'] != 'DONE')
    counts = {r['status']: r['n'] for r in query(
        'SELECT status, COUNT(*) AS n FROM dbo.doc_record WHERE batch_id = ? GROUP BY status', batch_id)}
    candidates = query("""SELECT position, candidate_name AS name, votes FROM dbo.election_candidate
                          WHERE election_id = ? AND candidate_name NOT LIKE 'None of the Above%'
                          ORDER BY position""", row['electionId']) if row['electionId'] else []
    return {**_public(row), 'pages': pages, 'routes': routes, 'statusCounts': counts,
            'toCheck': counts.get('CHECK', 0), 'electionCandidates': candidates,
            'pagesDone': sum(p['status'] == 'DONE' for p in pages),
            'pagesFailed': sum(p['status'] == 'FAILED' for p in pages),
            'estimate': doc_reader.estimate(row['docType'], unread or Counter(routes), row['doubleCheck'])}


@router.get('/{batch_id}/records')
def records(batch_id: int, show: Literal['check', 'all'] = 'check', page: int = 0, pageSize: int = 100,
            pageNo: int | None = None, user: CurrentUser = Depends(require('documents.read'))) -> dict:
    row = _batch(batch_id, user)
    page_size = max(10, min(pageSize, 500))
    where, params = ['batch_id = ?'], [batch_id]
    if show == 'check':
        where.append("status = 'CHECK'")
    if pageNo is not None:
        where.append('page_no = ?')
        params.append(pageNo)
    clause = ' AND '.join(where)
    total = query_one(f'SELECT COUNT(*) AS n FROM dbo.doc_record WHERE {clause}', *params)['n']
    rows = query(f"""SELECT record_id AS id, page_no AS pageNo, seq, data, problems, status
                     FROM dbo.doc_record WHERE {clause} ORDER BY page_no, seq
                     OFFSET ? ROWS FETCH NEXT ? ROWS ONLY""", *params, page * page_size, page_size)
    for r in rows:
        r['data'] = pii.open_json(r['data'])
        r['problems'] = json.loads(r['problems']) if r['problems'] else []
    return {'docType': row['docType'], 'total': total, 'page': page, 'pageSize': page_size, 'rows': rows}


@router.get('/{batch_id}/pages/{page_no}/image')
def page_image(batch_id: int, page_no: int, dpi: int = 110,
               user: CurrentUser = Depends(require('documents.read'))) -> Response:
    row = _batch(batch_id, user)
    if not 1 <= page_no <= row['pageCount']:
        raise not_found(f'Page {page_no} not found')
    doc = doc_reader.open_pdf(row['storedName'])
    try:
        png = doc[page_no - 1].get_pixmap(dpi=max(50, min(dpi, 200))).tobytes('png')
    finally:
        doc.close()
    return Response(png, media_type='image/png', headers={'Cache-Control': 'private, max-age=3600'})


# ------------------------------------------------------------------ correcting

FIELDS = {
    'VOTER_ROLL': {'serial': int, 'epic': str, 'name': str, 'relation': str, 'relativeName': str, 'houseNo': str,
                   'age': int, 'gender': str, 'deleted': bool},
    'FORM20': {'kind': str, 'boothNo': str, 'votes': list, 'totalValid': int, 'rejected': int, 'nota': int,
               'total': int, 'tendered': int},
    'TABLE': {'cells': list},
}
CHOICES = {'relation': {'FATHER', 'HUSBAND', 'MOTHER', 'OTHER'}, 'gender': {'M', 'F', 'T'},
           'kind': {'booth', 'postal', 'total', 'other'}}


class RecordIn(BaseModel):
    data: dict | None = None
    status: Literal['OK', 'EDITED', 'SKIP', 'CHECK']


def _clean_edit(doc_type: str, data: dict) -> dict:
    out = {}
    for key, value in data.items():
        kind = FIELDS[doc_type].get(key)
        if kind is None:
            raise invalid(f'Unknown field {key}')
        if value in (None, ''):
            out[key] = None if kind is not list else []
        elif kind is int:
            out[key] = doc_reader._int(value)
        elif kind is bool:
            out[key] = bool(value)
        elif kind is list:
            if not isinstance(value, list):
                raise invalid(f'{key} must be a list')
            out[key] = [doc_reader._int(v) for v in value] if key == 'votes' else [doc_reader._text(v) for v in value]
        else:
            text = doc_reader._text(value)
            out[key] = text.upper().replace(' ', '') if key in ('epic', 'boothNo') and text else text
        if key in CHOICES and out[key] is not None and out[key] not in CHOICES[key]:
            raise invalid(f'{key} must be one of {", ".join(sorted(CHOICES[key]))}')
    return out


@router.patch('/{batch_id}/records/{record_id}')
def edit_record(batch_id: int, record_id: int, body: RecordIn,
                user: CurrentUser = Depends(require('documents.read'))) -> dict:
    row = _batch(batch_id, user)
    _editable(row)
    rec = query_one('SELECT data FROM dbo.doc_record WHERE batch_id = ? AND record_id = ?', batch_id, record_id)
    if rec is None:
        raise not_found(f'Record {record_id} not found')
    data = pii.open_json(rec['data'])
    status = body.status
    if body.data:
        data.update(_clean_edit(row['docType'], body.data))
        # A person has looked at it: the reading's doubts no longer apply
        data.pop('secondReading', None)
        data['partial'] = False
        if status == 'OK':
            status = 'EDITED'
    problems = doc_reader.record_problems(row['docType'], data)
    with transaction() as cur:
        cur.execute("""UPDATE dbo.doc_record SET data = ?, problems = ?, status = ?,
                              edited_by = CASE WHEN ? = 'CHECK' THEN NULL ELSE ? END,
                              edited_at = SYSUTCDATETIME()
                       WHERE record_id = ?""",
                    doc_reader.seal(row['docType'], data),
                    json.dumps(problems, ensure_ascii=False) if problems else None, status, status, user.code,
                    record_id)
    return {'id': record_id, 'data': data, 'problems': problems, 'status': status}


# Problems "accept all" cannot settle: such a record could not be saved, so a person must correct it or leave it out
_BLOCKING = ('Serial number missing', 'Name missing')


@router.post('/{batch_id}/records/accept-all')
def accept_all(batch_id: int, request: Request, user: CurrentUser = Depends(require('documents.read'))) -> dict:
    """Every record still to check is accepted as read, in one go (the problems stay on each record for the
    record). Records without a serial or a name, or with a serial or EPIC read twice, stay to check: they could not
    be saved as they are."""
    row = _batch(batch_id, user)
    _editable(row)
    rows = query("SELECT record_id, problems FROM dbo.doc_record WHERE batch_id = ? AND status = 'CHECK'", batch_id)
    accept, left = [], 0
    for r in rows:
        problems = json.loads(r['problems']) if r['problems'] else []
        if any(p in _BLOCKING or ' appears ' in p for p in problems):
            left += 1
        else:
            accept.append(r['record_id'])
    with transaction() as cur:
        for chunk in (accept[i:i + 500] for i in range(0, len(accept), 500)):
            cur.execute(f"""UPDATE dbo.doc_record SET status = 'OK', edited_by = ?, edited_at = SYSUTCDATETIME()
                            WHERE batch_id = ? AND status = 'CHECK' AND record_id IN ({','.join('?' * len(chunk))})""",
                        user.code, batch_id, *chunk)
        audit('UPDATE', 'doc_batch', str(batch_id), user.code, request,
              f'accepted {len(accept)} records as read in one go; {left} left to check', cur=cur)
    doc_reader.check_batch(batch_id)
    return {**detail(batch_id, user), 'accepted': len(accept), 'left': left}


class ElectionIn(BaseModel):
    electionId: int


@router.put('/{batch_id}/election')
def set_election(batch_id: int, body: ElectionIn, user: CurrentUser = Depends(require('documents.read'))) -> dict:
    """Which election a Form 20 belongs to; its columns are then matched with that election's candidates."""
    row = _batch(batch_id, user)
    _editable(row)
    if row['docType'] != 'FORM20':
        raise invalid('Only a Form 20 belongs to an election.')
    if not query_one('SELECT 1 AS x FROM dbo.election WHERE election_id = ?', body.electionId):
        raise invalid('Unknown election.')
    with transaction() as cur:
        cur.execute('UPDATE dbo.doc_batch SET election_id = ? WHERE batch_id = ?', body.electionId, batch_id)
    doc_reader.check_batch(batch_id)
    return detail(batch_id, user)


@router.post('/{batch_id}/check')
def recheck(batch_id: int, user: CurrentUser = Depends(require('documents.read'))) -> dict:
    row = _batch(batch_id, user)
    _editable(row)
    doc_reader.check_batch(batch_id)
    return detail(batch_id, user)


# ------------------------------------------------------------------ saving

class MappingIn(BaseModel):
    column: int
    position: int | None


class SaveIn(BaseModel):
    # Needed when a check over the whole document failed (a serial missing, totals not matching)
    acceptFailedChecks: bool = False
    partNo: int | None = None
    electionId: int | None = None
    mapping: list[MappingIn] | None = None


@router.post('/{batch_id}/save')
def save(batch_id: int, request: Request, body: SaveIn = SaveIn(),
         user: CurrentUser = Depends(require('documents.read'))) -> dict:
    row = _batch(batch_id, user)
    _editable(row)
    if row['docType'] == 'TABLE':
        raise invalid('A table is not saved into Politex; download it as Excel.')
    summary = doc_reader.check_batch(batch_id)
    if summary['pagesPending'] or summary['pagesFailed']:
        raise invalid('Some pages are not read yet or failed. Read them again before saving.')
    if summary['toCheck']:
        raise invalid(f"{summary['toCheck']} records still need checking: correct them, accept them as they are, "
                      'or leave them out.')
    failed = [c['name'] for c in summary['checks'] if not c['ok']]
    if failed and not body.acceptFailedChecks:
        raise ApiProblem(409, 'CHECKS_FAILED', 'Some checks on the whole document failed: ' + '; '.join(failed) +
                         '. Read the affected pages again, or confirm you have looked into it.', {'failed': failed})
    recs = [r for r in doc_reader.load_records(batch_id, row['docType']) if r['status'] != 'SKIP']
    saved = _save_voters(row, recs, body, summary) if row['docType'] == 'VOTER_ROLL' else \
        _save_form20(row, recs, body, summary)
    with transaction() as cur:
        cur.execute("""UPDATE dbo.doc_batch SET status = 'SAVED', saved_rows = ?, saved_at = SYSUTCDATETIME()
                       WHERE batch_id = ?""", saved, batch_id)
        audit('IMPORT', 'doc_batch', str(batch_id), user.code, request,
              f"{row['docType']}: {saved} rows" + (f"; saved with failed checks: {'; '.join(failed)}" if failed else ''),
              cur=cur)
    return detail(batch_id, user)


def _save_voters(row: dict, recs: list[dict], body: SaveIn, summary: dict) -> int:
    # Typed by a person: a misread part number would replace another part of the roll
    part_no = body.partNo
    if not part_no:
        read_as = summary.get('partNo')
        raise invalid('Enter the part number from the PDF before saving' +
                      (f' (it was read as {read_as}; check it).' if read_as else '.'))
    ac = query_one('SELECT TOP 1 ac_number FROM dbo.constituency WHERE active = 1 ORDER BY ac_number')
    # Each voter in the section printed on their own page (a part covers several sections)
    sections = doc_reader.page_sections(query('SELECT page_no, kind, header FROM dbo.doc_page WHERE batch_id = ?',
                                              row['id']))
    for r in recs:
        r['data']['section'] = sections.get(r['page_no']) or summary.get('section')
    voters = [r['data'] for r in recs if not r['data'].get('deleted')]
    serials = [v['serial'] for v in voters]
    if None in serials:
        raise invalid('A record has no serial number. Enter it, or leave the record out.')
    if len(set(serials)) != len(serials):
        raise invalid('Two records have the same serial number. Correct one, or leave it out.')
    if any(not v['name'] for v in voters):
        raise invalid('A record has no name. Enter it, or leave the record out.')
    with transaction() as cur:
        cur.execute('DELETE FROM campaign.elector WHERE ac_no = ? AND part_no = ?', ac['ac_number'], part_no)
        cur.fast_executemany = True
        cur.executemany("""INSERT INTO campaign.elector (ac_no, part_no, serial_no, epic_no, full_name, relation,
                                  relative_name, house_no, age, gender, section_name, source_batch)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        [(ac['ac_number'], part_no, v['serial'], v['epic'], v['name'][:150], v['relation'],
                          (v['relativeName'] or '')[:150] or None, (v['houseNo'] or '')[:40] or None, v['age'],
                          v['gender'], (v['section'] or '')[:200] or None, row['id']) for v in voters])
    return len(voters)


def _save_form20(row: dict, recs: list[dict], body: SaveIn, summary: dict) -> int:
    election_id = body.electionId or row['electionId']
    if not election_id:
        raise invalid('Choose the election this Form 20 belongs to.')
    candidates = summary.get('candidates') or []
    mapping = {m.column: m.position for m in body.mapping} if body.mapping else {
        m['column']: m['position'] for m in doc_reader.suggest_mapping(election_id, summary['columnTotals'])}
    if any(mapping.get(i) is None for i in range(len(candidates))):
        raise invalid('Match every candidate column with a candidate in Election history.')
    positions = {c['position'] for c in query('SELECT position FROM dbo.election_candidate WHERE election_id = ?',
                                              election_id)}
    if not set(mapping.values()) <= positions or len(set(mapping.values())) != len(mapping):
        raise invalid('Each column must be matched with a different candidate of this election.')
    booths = [r['data'] for r in recs if r['data']['kind'] in ('booth', 'postal')]
    keys = ['POSTAL' if b['kind'] == 'postal' else b['boothNo'] for b in booths]
    if any(not k for k in keys) or len(set(keys)) != len(keys):
        raise invalid('Every polling station needs its own number. Correct or leave out the repeated ones.')
    with transaction() as cur:
        cur.execute('DELETE FROM dbo.booth_result WHERE election_id = ?', election_id)
        for n, (key, b) in enumerate(zip(keys, booths), 1):
            cur.execute("""INSERT INTO dbo.booth_result (election_id, booth_no, sort_no, total_valid, rejected, nota,
                                  total_votes, tendered, source_batch) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        election_id, key[:10], 999999 if key == 'POSTAL' else (b['serial'] or n), b['totalValid'],
                        b['rejected'], b['nota'], b['total'], b['tendered'], row['id'])
            cur.executemany("""INSERT INTO dbo.booth_candidate_votes (election_id, booth_no, position, votes)
                               VALUES (?, ?, ?, ?)""",
                            [(election_id, key[:10], mapping[i], v or 0) for i, v in enumerate(b['votes'])])
        cur.execute('UPDATE dbo.doc_batch SET election_id = ? WHERE batch_id = ?', election_id, row['id'])
    return len(booths)


# ------------------------------------------------------------------ export and delete

@router.get('/{batch_id}/export')
def export(batch_id: int, request: Request, user: CurrentUser = Depends(require('documents.read'))):
    row = _batch(batch_id, user)
    recs = [r for r in doc_reader.load_records(batch_id, row['docType']) if r['status'] != 'SKIP']
    summary = row['summary'] or {}
    wb = Workbook()
    ws = wb.active
    ws.title = 'Data'
    if row['docType'] == 'VOTER_ROLL':
        ws.append(['Page', 'Serial', 'EPIC', 'Name', 'Relation', "Relative's name", 'House no', 'Age', 'Gender',
                   'Deleted', 'Status', 'Problems'])
        for r in recs:
            d = r['data']
            ws.append([r['page_no'], d['serial'], d['epic'], d['name'], d['relation'], d['relativeName'],
                       d['houseNo'], d['age'], d['gender'], 'yes' if d['deleted'] else '', r['status'],
                       '; '.join(r['problems'])])
    elif row['docType'] == 'FORM20':
        candidates = summary.get('candidates') or []
        ws.append(['Page', 'Row', 'Polling station', *candidates, 'Total valid', 'Rejected', 'NOTA', 'Total',
                   'Tendered', 'Status', 'Problems'])
        for r in recs:
            d = r['data']
            votes = (d['votes'] + [None] * len(candidates))[:len(candidates)]
            ws.append([r['page_no'], d['kind'], d['boothNo'], *votes, d['totalValid'], d['rejected'], d['nota'],
                       d['total'], d['tendered'], r['status'], '; '.join(r['problems'])])
    else:
        columns = summary.get('columns') or []
        ws.append(['Page', *columns, 'Status', 'Problems'])
        for r in recs:
            cells = r['data']['cells']
            ws.append([r['page_no'], *(cells + [None] * len(columns))[:max(len(columns), len(cells))],
                       r['status'], '; '.join(r['problems'])])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    ws.freeze_panes = 'A2'
    buffer = io.BytesIO()
    wb.save(buffer)
    audit('EXPORT', 'doc_batch', str(batch_id), user.code, request, f"{row['docType']}: {len(recs)} rows")
    name = row['fileName'].rsplit('.', 1)[0] + '.xlsx'
    return StreamingResponse(io.BytesIO(buffer.getvalue()),
                             media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                             headers={'Content-Disposition': f'attachment; filename="{name.encode("ascii", "ignore").decode() or "document.xlsx"}"'})


@router.delete('/{batch_id}', status_code=204)
def delete(batch_id: int, request: Request, user: CurrentUser = Depends(require('documents.read'))) -> Response:
    row = _batch(batch_id, user)
    if row['status'] == 'SAVED':
        raise invalid('A saved document stays as the record of where the data came from.')
    if row['reading']:
        raise invalid('Stop reading before removing the document.')
    with transaction() as cur:
        cur.execute('DELETE FROM dbo.doc_batch WHERE batch_id = ?', batch_id)
        audit('DELETE', 'doc_batch', str(batch_id), user.code, request, row['fileName'], cur=cur)
    (doc_reader.documents_dir() / row['storedName']).unlink(missing_ok=True)
    return Response(status_code=204)
