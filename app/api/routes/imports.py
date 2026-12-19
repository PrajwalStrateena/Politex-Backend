"""
Import an office complaint register (Excel or CSV) in four steps:

1. POST /imports                 upload: reads the file, keeps every row as it was (dbo.import_row.raw_data)
                                 and suggests which column is which (Marathi, Hindi or English headings)
2. POST /imports/{id}/preview    with the column mapping: cleans each row (text, mobile, date, place,
                                 category), flags duplicates and problems, stores the cleaned row
3. POST /imports/{id}/commit     saves the ready rows as complaints (source 'Imported register')
4. GET  /imports, /imports/{id}  history and the result of each import

Nothing is saved as a complaint until step 3, and a batch can be previewed again (after fixing
the mapping or picking places by hand) as often as needed.

The file's rows hold citizen names, numbers and addresses, so raw_data and cleaned_data are stored encrypted
(app/services/pii.py), like the contact details on dbo.complaint.
"""

import csv
import io
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Request, UploadFile
from pydantic import BaseModel, Field

from app.api.routes.complaints import DUPLICATE_WINDOW_DAYS, IST, _mask_mobile, _utc
from app.core.auth import CurrentUser, audit, require
from app.core.db import query, query_one, rows_of, transaction
from app.core.errors import ApiProblem, invalid, not_found
from app.services import cleaning, pii
from app.services.language import detect_language
from app.services.legacy_fonts import font_kind, kruti_to_unicode, looks_like_krutidev

router = APIRouter(prefix='/imports', tags=['imports'])

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
SAMPLE_ROWS = 5
FIELD_LABELS = {
    'description': 'Complaint', 'receivedAt': 'Complaint date', 'citizenName': 'Citizen name',
    'citizenMobile': 'Mobile', 'place': 'Village or ward', 'category': 'Category',
}
DEVANAGARI = re.compile(r'[ऀ-ॿ]')


# ------------------------------------------------------------------ reading the file

def _decode(data: bytes) -> tuple[str, str, str | None]:
    """(text, encoding, warning). Excel's 'CSV UTF-8' has a BOM; plain 'CSV' is Windows-1252."""
    if data.startswith(b'\xef\xbb\xbf'):
        return data[3:].decode('utf-8'), 'utf-8', None
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16'), 'utf-16', None
    try:
        return data.decode('utf-8'), 'utf-8', None
    except UnicodeDecodeError:
        pass
    if data[:200].count(b'\x00') > 20:
        try:
            return data.decode('utf-16-le'), 'utf-16', None
        except UnicodeDecodeError:
            pass
    return (data.decode('cp1252', errors='replace'), 'windows-1252',
            'The file is not UTF-8, so Marathi text may be lost. In Excel use Save As → "CSV UTF-8", '
            'or upload the .xlsx file instead.')


def _cell(value):
    """JSON-safe cell: dates as dd/mm/yyyy HH:MM (read back day-first), whole floats as ints."""
    if value is None:
        return None
    if isinstance(value, datetime):
        # Excel dates without a time come back as midnight; keep just the date (read as 10:00)
        return value.strftime('%d/%m/%Y' if (value.hour, value.minute) == (0, 0) else '%d/%m/%Y %H:%M')
    if hasattr(value, 'strftime'):
        return value.strftime('%d/%m/%Y')
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip()
    return text or None


def _read_rows(name: str, data: bytes) -> tuple[list[list], str, str | None, list[list]]:
    """All rows as lists of cells, the encoding, a warning if any, and each text cell's legacy font (Excel only)."""
    ext = Path(name).suffix.lower()
    if ext in ('.xlsx', '.xlsm'):
        from openpyxl import load_workbook
        try:
            book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:
            raise invalid('This Excel file could not be opened. Save it again as .xlsx and retry.')
        sheet = book.active or book.worksheets[0]
        rows, fonts = [], []
        for row in sheet.iter_rows():
            rows.append([_cell(c.value) for c in row])
            fonts.append([font_kind(getattr(getattr(c, 'font', None), 'name', None))
                          if isinstance(c.value, str) else None for c in row])
        book.close()
        return rows, 'xlsx', None, fonts
    if ext == '.xls':
        raise invalid('Old .xls files are not supported. Open it in Excel and Save As .xlsx or "CSV UTF-8".')
    if ext not in ('.csv', '.txt'):
        raise invalid('Upload an Excel (.xlsx) or CSV file.')
    text, encoding, warning = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t|')
    except csv.Error:
        dialect = csv.excel
    rows = [[_cell(v) for v in row] for row in csv.reader(io.StringIO(text), dialect)]
    return rows, encoding, warning, []


def _legacy_columns(headers: list[str], table: list[tuple[int, dict]], rows: list[list],
                    fonts: list[list]) -> dict[str, str]:
    """heading -> 'krutidev' | 'shreelipi' for columns typed in a legacy font.

    Excel: the font most of the column's text cells use. CSV (the font is lost): a guess from how the text reads.
    """
    found: dict[str, str] = {}
    if fonts:
        for i, h in enumerate(headers):
            kinds = [fonts[line - 1][i] for line, _ in table
                     if i < len(rows[line - 1]) and isinstance(rows[line - 1][i], str)]
            legacy = [k for k in kinds if k]
            if kinds and len(legacy) * 2 > len(kinds):
                found[h] = max(set(legacy), key=legacy.count)
        return found
    for h in headers:
        if looks_like_krutidev([values.get(h) for _, values in table[:200]]):
            found[h] = 'krutidev'
    return found


def _converted_sample(headers: list[str], sample: list[dict]) -> dict[str, list[str]]:
    """The sample values of each column with Latin text, as they read once converted from Kruti Dev."""
    out: dict[str, list[str]] = {}
    for h in headers:
        values = [v for v in (r.get(h) for r in sample) if isinstance(v, str) and v and not DEVANAGARI.search(v)]
        if values:
            out[h] = [kruti_to_unicode(v) for v in values[:3]]
    return out


def _table(rows: list[list]) -> tuple[list[str], list[tuple[int, dict]]]:
    """Headings from the first non-empty row; data rows as (line number in the file, {heading: value})."""
    rows = [(i + 1, r) for i, r in enumerate(rows)]
    rows = [(n, r) for n, r in rows if any(v not in (None, '') for v in r)]
    if not rows:
        raise invalid('The file is empty.')
    header_line, header = rows[0]
    width = max(len(r) for _, r in rows)
    headers, seen = [], set()
    for i in range(width):
        h = cleaning.clean_text(header[i]) if i < len(header) and header[i] is not None else ''
        h = h or f'Column {i + 1}'
        while h in seen:
            h = f'{h} ({i + 1})'
        seen.add(h)
        headers.append(h)
    data = [(n, {headers[i]: (r[i] if i < len(r) else None) for i in range(width)}) for n, r in rows[1:]]
    if not data:
        raise invalid('The file has headings but no rows.')
    if len(data) > MAX_ROWS:
        raise invalid(f'The file has {len(data):,} rows; import at most {MAX_ROWS:,} at a time.')
    return headers, data


# ------------------------------------------------------------------ helpers

def _batch(batch_id: int) -> dict:
    row = query_one("""SELECT b.batch_id AS id, b.file_name AS fileName, b.file_type AS fileType,
                              b.encoding, b.column_mapping AS mapping, b.status, b.total_rows AS totalRows,
                              b.imported_rows AS importedRows, b.duplicate_rows AS duplicateRows,
                              b.failed_rows AS failedRows, b.started_at AS startedAt, b.finished_at AS finishedAt,
                              b.uploaded_by AS uploadedBy, u.full_name AS uploadedByName
                       FROM dbo.import_batch b LEFT JOIN dbo.app_user u ON u.code = b.uploaded_by
                       WHERE b.batch_id = ?""", batch_id)
    if row is None:
        raise not_found(f'Import {batch_id} not found')
    settings = json.loads(row.pop('mapping') or '{}')
    row['mapping'] = settings.get('mapping', {})
    row['defaults'] = settings.get('defaults', {})
    row['headers'] = settings.get('headers', [])
    row['warning'] = settings.get('warning')
    # Columns typed in a legacy font: what was found in the file, and which ones are converted from Kruti Dev
    row['legacyFonts'] = settings.get('legacyFonts', {})
    row['convert'] = settings.get('convert', [h for h, k in row['legacyFonts'].items() if k == 'krutidev'])
    return row


def _sample(batch_id: int) -> list[dict]:
    rows = query('SELECT TOP (?) raw_data FROM dbo.import_row WHERE batch_id = ? ORDER BY line_no',
                 SAMPLE_ROWS, batch_id)
    return [pii.open_json(r['raw_data']) for r in rows]


def _scope_codes(user: CurrentUser) -> set[str] | None:
    if not user.geo_scope:
        return None
    return {r['code'] for r in query('SELECT code FROM dbo.fn_geo_descendants(?)', user.geo_scope)}


# ------------------------------------------------------------------ 1. upload

@router.post('', status_code=201)
async def upload(request: Request, file: UploadFile = File(...),
                 user: CurrentUser = Depends(require('grievances.assign'))) -> dict:
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise invalid('The file is larger than 5 MB. Split it and import the parts.')
    name = Path(file.filename or 'register.csv').name[:200]
    rows, encoding, warning, fonts = _read_rows(name, data)
    headers, table = _table(rows)
    mapping = cleaning.suggest_mapping(headers)
    legacy = _legacy_columns(headers, table, rows, fonts)
    shree = [h for h, k in legacy.items() if k == 'shreelipi']
    if shree:
        note = (f'{", ".join(shree)} {"is" if len(shree) == 1 else "are"} typed in a Shree-Lipi font, which '
                'Politex cannot convert yet. Convert the file to Unicode in Shree-Lipi and upload it again, '
                'or the text is imported as it is.')
        warning = f'{warning} {note}' if warning else note
    settings = {'headers': headers, 'mapping': mapping, 'defaults': {}, 'warning': warning, 'legacyFonts': legacy}
    with transaction() as cur:
        cur.execute("""SET NOCOUNT ON;
                       INSERT INTO dbo.import_batch (file_name, file_type, source_channel, encoding, column_mapping,
                                                     uploaded_by, total_rows)
                       VALUES (?, ?, 'IMPORT', ?, ?, ?, ?);
                       SELECT CAST(SCOPE_IDENTITY() AS INT) AS id;""",
                    name, 'xlsx' if encoding == 'xlsx' else 'csv',
                    'krutidev' if 'krutidev' in legacy.values() else encoding,
                    json.dumps(settings, ensure_ascii=False), user.code, len(table))
        while cur.description is None:
            cur.nextset()
        batch_id = rows_of(cur)[0]['id']
        cur.fast_executemany = True
        cur.executemany('INSERT INTO dbo.import_row (batch_id, line_no, raw_data) VALUES (?, ?, ?)',
                        [(batch_id, line, pii.seal_json(values)) for line, values in table])
        audit('IMPORT', 'import_batch', str(batch_id), user.code, request,
              f'Uploaded {name}: {len(table)} rows', cur=cur)
    return _with_sample(batch_id)


def _with_sample(batch_id: int) -> dict:
    batch, sample = _batch(batch_id), _sample(batch_id)
    return {**batch, 'sample': sample, 'sampleConverted': _converted_sample(batch['headers'], sample),
            'fields': FIELD_LABELS}


# ------------------------------------------------------------------ 2. preview

class Defaults(BaseModel):
    categoryId: str | None = None
    geoId: str | None = None


class RowFix(BaseModel):
    geoId: str | None = None
    categoryId: str | None = None
    skip: bool = False


class PreviewIn(BaseModel):
    mapping: dict[str, str | None]
    defaults: Defaults = Defaults()
    fixes: dict[int, RowFix] = Field(default_factory=dict, description='By line number')
    convert: list[str] | None = Field(default=None, description='Headings of columns typed in Kruti Dev, to '
                                                               'convert; leave out to keep what was found')


def _clean_row(raw: dict, mapping: dict, defaults: Defaults, fix: RowFix | None, ctx: dict) -> dict:
    """One row → cleaned values, status (ready / duplicate / problem / skipped), problems and notes."""
    converted = False

    def col(field: str):
        nonlocal converted
        heading = mapping.get(field)
        value = raw.get(heading) if heading else None
        if heading in ctx['convert'] and isinstance(value, str) and not DEVANAGARI.search(value):
            converted = True
            return kruti_to_unicode(value)
        return value

    problems: list[str] = []
    notes: list[str] = []
    out: dict = {'status': 'ready'}

    if fix and fix.skip:
        return {'status': 'skipped', 'problems': [], 'notes': ['Skipped by you']}

    # Complaint text
    original = cleaning.clean_text(col('description'))
    description = original[:2000]
    if len(original) > 2000:
        notes.append('Complaint text cut to 2,000 characters')
    if len(description) < 10:
        problems.append('Complaint text is missing or too short')
    out['description'] = description
    language = detect_language(description)
    out['languageCode'] = language.code
    out['romanized'] = language.romanized

    # Date
    received, problem = cleaning.parse_date(col('receivedAt'), today=ctx['today'])
    if problem:
        problems.append(problem)
    out['receivedAt'] = received.strftime('%Y-%m-%dT%H:%M') if received else None

    # Citizen
    name = cleaning.clean_text(col('citizenName'))[:120] or None
    out['citizenName'] = name
    raw_mobile = col('citizenMobile')
    mobile = cleaning.clean_mobile(raw_mobile)
    if raw_mobile not in (None, '') and mobile is None:
        notes.append(f'Mobile "{raw_mobile}" is not a 10-digit number, left blank')
    out['citizenMobile'] = mobile

    # Place
    place_text = cleaning.clean_text(col('place'))
    out['placeText'] = place_text or None
    if fix and fix.geoId:
        geo = ctx['geo'].get(fix.geoId)
        out['place'] = {'code': fix.geoId, 'name': geo, 'how': 'chosen'} if geo else None
        if not geo:
            problems.append('The chosen village or ward does not exist')
    else:
        match = cleaning.match_place(place_text) if place_text else cleaning.PlaceMatch(None, None, 'none')
        if match.code:
            out['place'] = {'code': match.code, 'name': match.name, 'how': match.how, 'score': match.score}
        elif defaults.geoId:
            out['place'] = {'code': defaults.geoId, 'name': ctx['geo'].get(defaults.geoId), 'how': 'default'}
        else:
            out['place'] = None
            problems.append(f'Village or ward "{place_text}" not recognised' if place_text
                            else 'No village or ward')
    if out['place'] and ctx['scope'] is not None and out['place']['code'] not in ctx['scope']:
        problems.append(f'{out["place"]["name"]} is outside your area')

    # Category: chosen, the file's column, the keywords in the text, then the default
    category, how, word = None, None, None
    if fix and fix.categoryId:
        category, how = ctx['categories'].get(fix.categoryId), 'chosen'
    if category is None and col('category'):
        category, how = cleaning.match_category(col('category')), 'column'
    if category is None and description:
        category, word = cleaning.suggest_category(description)
        how = 'keyword' if category else None
    if category is None and defaults.categoryId:
        category, how = ctx['categories'].get(defaults.categoryId), 'default'
    if category is None:
        problems.append('Category not found; pick one or set a default')
        out['category'] = None
    else:
        out['category'] = {'code': category['code'], 'name': category['name_en'], 'how': how, 'keyword': word,
                           'departmentId': category['default_department'], 'priorityId': category['default_priority']}

    # Duplicates: same row earlier in this file, or already in Politex
    if not problems:
        code = out['category']['code']
        digest = pii.dedupe_hash(mobile, code, description)
        key = digest.hex()
        if key in ctx['seen']:
            out['status'] = 'duplicate'
            out['duplicateOf'] = f'line {ctx["seen"][key]}'
        elif digest in ctx['hashes']:
            out['status'] = 'duplicate'
            out['duplicateOf'] = ctx['hashes'][digest]
        elif mobile and received:
            when = _utc(received)
            for ticket, at in ctx['open'].get((pii.mobile_hash(mobile), code), []):
                if abs(when - at) <= timedelta(days=DUPLICATE_WINDOW_DAYS):
                    out['status'] = 'duplicate'
                    out['duplicateOf'] = ticket
                    break
        ctx['seen'].setdefault(key, ctx['line'])
    if problems:
        out['status'] = 'problem'
    if converted:
        notes.append('Converted from Kruti Dev to Unicode')
    out['problems'] = problems
    out['notes'] = notes
    return out


def _context(user: CurrentUser) -> dict:
    cleaning.reset_cache()  # pick up master changes (new aliases, keywords) on every preview
    hashes = {r['h']: r['t'] for r in query('SELECT dedupe_hash AS h, ticket_no AS t FROM dbo.complaint '
                                           'WHERE dedupe_hash IS NOT NULL')}
    open_: dict[tuple, list] = {}
    for r in query("""SELECT c.citizen_mobile_hash AS m, c.category_code AS c, c.ticket_no AS t, c.received_at AS at
                      FROM dbo.complaint c JOIN dbo.complaint_status s ON s.code = c.status_code AND s.is_open = 1
                      WHERE c.citizen_mobile_hash IS NOT NULL"""):
        # query() returns UTC times as ISO text ending in Z; compare as naive UTC like _utc()
        open_.setdefault((r['m'], r['c']), []).append((r['t'], datetime.fromisoformat(r['at'].rstrip('Z'))))
    return {
        'today': datetime.now(IST).date(),
        'geo': {r['code']: r['name_en'] for r in query('SELECT code, name_en FROM dbo.geo_node WHERE active = 1')},
        'categories': {r['code']: r for r in query(
            'SELECT code, name_en, default_department, default_priority FROM dbo.complaint_category WHERE active = 1')},
        'scope': _scope_codes(user), 'hashes': hashes, 'open': open_, 'seen': {}, 'line': 0, 'convert': set(),
    }


def _public_row(line: int, raw: dict, cleaned: dict, user: CurrentUser) -> dict:
    row = {'line': line, **cleaned}
    if not user.can('pii.reveal'):
        row['citizenMobile'] = _mask_mobile(cleaned.get('citizenMobile'))
    row.pop('hash', None)
    return row


def _summary(rows: list[dict]) -> dict:
    counts = {s: 0 for s in ('ready', 'duplicate', 'problem', 'skipped')}
    for r in rows:
        counts[r['status']] += 1
    return counts


@router.post('/{batch_id}/preview')
def preview(batch_id: int, body: PreviewIn, user: CurrentUser = Depends(require('grievances.assign'))) -> dict:
    batch = _batch(batch_id)
    if batch['status'] in ('IMPORTED', 'PARTIAL'):
        raise ApiProblem(409, 'ALREADY_IMPORTED', 'This file has already been imported.')
    headers = set(batch['headers'])
    mapping = {f: (h if h in headers else None) for f, h in body.mapping.items() if f in FIELD_LABELS}
    if not mapping.get('description'):
        raise invalid('Choose the column that holds the complaint text.',
                      [{'field': 'description', 'message': 'Required'}])
    if not mapping.get('receivedAt'):
        raise invalid('Choose the column that holds the complaint date.',
                      [{'field': 'receivedAt', 'message': 'Required'}])
    ctx = _context(user)
    convert = batch['convert'] if body.convert is None else [h for h in body.convert if h in headers]
    ctx['convert'] = set(convert)
    for code, what in ((body.defaults.geoId, ctx['geo']), (body.defaults.categoryId, ctx['categories'])):
        if code and code not in what:
            raise invalid(f'Unknown default "{code}"')

    rows = query('SELECT row_id, line_no, raw_data FROM dbo.import_row WHERE batch_id = ? ORDER BY line_no', batch_id)
    results, updates = [], []
    status_of = {'ready': 'PENDING', 'duplicate': 'DUPLICATE', 'problem': 'FAILED', 'skipped': 'SKIPPED'}
    for r in rows:
        raw = pii.open_json(r['raw_data'])
        ctx['line'] = r['line_no']
        cleaned = _clean_row(raw, mapping, body.defaults, body.fixes.get(r['line_no']), ctx)
        results.append(_public_row(r['line_no'], raw, cleaned, user))
        message = '; '.join(cleaned['problems'])[:500] or None
        updates.append((pii.seal_json(cleaned), status_of[cleaned['status']], message, r['row_id']))

    settings = {'headers': batch['headers'], 'mapping': mapping, 'defaults': body.defaults.model_dump(),
                'warning': batch['warning'], 'legacyFonts': batch['legacyFonts'], 'convert': convert}
    counts = _summary(results)
    with transaction() as cur:
        cur.fast_executemany = True
        cur.executemany('UPDATE dbo.import_row SET cleaned_data = ?, status = ?, error_message = ? WHERE row_id = ?',
                        updates)
        cur.execute("""UPDATE dbo.import_batch SET column_mapping = ?, status = 'VALIDATED',
                         duplicate_rows = ?, failed_rows = ? WHERE batch_id = ?""",
                    json.dumps(settings, ensure_ascii=False), counts['duplicate'], counts['problem'], batch_id)
    return {**_batch(batch_id), 'counts': counts, 'rows': results}


# ------------------------------------------------------------------ 3. commit

class CommitIn(BaseModel):
    includeDuplicates: bool = False


@router.post('/{batch_id}/commit')
def commit(batch_id: int, request: Request, body: CommitIn = CommitIn(),
           user: CurrentUser = Depends(require('grievances.assign'))) -> dict:
    batch = _batch(batch_id)
    if batch['status'] != 'VALIDATED':
        raise ApiProblem(409, 'NOT_PREVIEWED' if batch['status'] == 'PENDING' else 'ALREADY_IMPORTED',
                         'Check the rows first.' if batch['status'] == 'PENDING'
                         else 'This file has already been imported.')
    wanted = ('PENDING', 'DUPLICATE') if body.includeDuplicates else ('PENDING',)
    rows = query(f"""SELECT row_id, line_no, cleaned_data FROM dbo.import_row
                     WHERE batch_id = ? AND status IN ({','.join('?' * len(wanted))}) ORDER BY line_no""",
                 batch_id, *wanted)
    if not rows:
        raise invalid('No rows are ready to import.')
    scope = _scope_codes(user)
    imported = []
    with transaction() as cur:
        for r in rows:
            c = pii.open_json(r['cleaned_data'])
            if scope is not None and c['place']['code'] not in scope:
                raise ApiProblem(403, 'FORBIDDEN', f'Line {r["line_no"]} is outside your area.')
            received = _utc(datetime.fromisoformat(c['receivedAt']))
            cat = c['category']
            sealed, digest, last4 = pii.mobile_columns(c['citizenMobile'])
            cur.execute(
                """SET NOCOUNT ON;
                   INSERT INTO dbo.complaint (category_code, department_code, priority_code, geo_code, location_text,
                     source_channel, language_code, citizen_name, citizen_mobile, citizen_mobile_hash,
                     citizen_mobile_last4, description, received_at, import_batch_id, dedupe_hash, created_by)
                   VALUES (?, ?, ?, ?, ?, 'IMPORT', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                   SELECT complaint_id AS id, ticket_no AS ticketNo FROM dbo.complaint
                   WHERE complaint_id = SCOPE_IDENTITY();""",
                cat['code'], cat['departmentId'], cat['priorityId'], c['place']['code'], c['placeText'],
                c['languageCode'], c['citizenName'], sealed, digest, last4, c['description'], received, batch_id,
                pii.dedupe_hash(c['citizenMobile'], cat['code'], c['description']), user.code)
            while cur.description is None:
                cur.nextset()
            saved = rows_of(cur)[0]
            cur.execute("UPDATE dbo.import_row SET status = 'IMPORTED', complaint_id = ? WHERE row_id = ?",
                        saved['id'], r['row_id'])
            imported.append({'line': r['line_no'], 'ticketNo': saved['ticketNo']})
        cur.execute("""SELECT SUM(CASE WHEN status = 'DUPLICATE' THEN 1 ELSE 0 END) AS dup,
                              SUM(CASE WHEN status = 'FAILED' THEN 1 ELSE 0 END) AS failed,
                              SUM(CASE WHEN status = 'IMPORTED' THEN 1 ELSE 0 END) AS done
                       FROM dbo.import_row WHERE batch_id = ?""", batch_id)
        n = rows_of(cur)[0]
        status = 'IMPORTED' if n['done'] == batch['totalRows'] else 'PARTIAL'
        cur.execute("""UPDATE dbo.import_batch SET status = ?, imported_rows = ?, duplicate_rows = ?, failed_rows = ?,
                         finished_at = SYSUTCDATETIME() WHERE batch_id = ?""",
                    status, n['done'], n['dup'] or 0, n['failed'] or 0, batch_id)
        audit('IMPORT', 'import_batch', str(batch_id), user.code, request,
              f'Imported {len(imported)} complaints from {batch["fileName"]}', cur=cur)
    return {**_batch(batch_id), 'imported': imported}


# ------------------------------------------------------------------ 4. history

@router.get('')
def history(user: CurrentUser = Depends(require('grievances.assign'))) -> list[dict]:
    return query("""SELECT TOP 100 b.batch_id AS id, b.file_name AS fileName, b.status, b.total_rows AS totalRows,
                           b.imported_rows AS importedRows, b.duplicate_rows AS duplicateRows,
                           b.failed_rows AS failedRows, b.started_at AS startedAt, b.finished_at AS finishedAt,
                           u.full_name AS uploadedByName
                    FROM dbo.import_batch b LEFT JOIN dbo.app_user u ON u.code = b.uploaded_by
                    ORDER BY b.batch_id DESC""")


@router.get('/{batch_id}')
def detail(batch_id: int, user: CurrentUser = Depends(require('grievances.assign'))) -> dict:
    batch = _batch(batch_id)
    rows = query("""SELECT r.line_no, r.raw_data, r.cleaned_data, r.status, c.ticket_no AS ticketNo
                    FROM dbo.import_row r LEFT JOIN dbo.complaint c ON c.complaint_id = r.complaint_id
                    WHERE r.batch_id = ? ORDER BY r.line_no""", batch_id)
    status_of = {'PENDING': 'ready', 'DUPLICATE': 'duplicate', 'FAILED': 'problem', 'SKIPPED': 'skipped',
                 'IMPORTED': 'imported'}
    results = []
    for r in rows:
        if r['cleaned_data'] is None:
            continue
        row = _public_row(r['line_no'], {}, pii.open_json(r['cleaned_data']), user)
        row['status'] = status_of[r['status']]
        row['ticketNo'] = r['ticketNo']
        results.append(row)
    counts = {s: sum(1 for r in results if r['status'] == s)
              for s in ('ready', 'duplicate', 'problem', 'skipped', 'imported')}
    return {**_with_sample(batch_id), 'counts': counts, 'rows': results}
