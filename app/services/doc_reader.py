"""
Read PDFs into checked records: voter roll parts, Form 20 result sheets, any table.

How a page is read, cheapest first:
- TEXT: the PDF has a real Unicode text layer. The text (not a picture) goes to the model: few tokens, no misread
  letters, and a model on this computer can do it.
- LEGACY: the text layer is Kruti Dev / DevLys (Marathi typed in an old font). It is converted to Unicode
  (app/services/legacy_fonts.py) and read as TEXT.
- IMAGE: a scanned or "image PDF" page (the CEO's voter rolls are published like this). The page is drawn as a
  picture. Voter roll pages are cut into strips at the white gaps or ruled lines between rows of boxes, so each
  call sees only a few boxes and none is skipped; a box cut at a strip's edge is read whole from the next strip.

The model only copies what is printed. Code decides the rest: relation and gender from the printed label, numbers
from Devanagari digits, and every check (EPIC format, ages, serial gaps, cover-page totals, Form 20 sums, the
comparison with the result in dbo.election). With "read twice", each picture is read again at another resolution
and any field the readings disagree on is flagged. Nothing is saved anywhere but the review tables until a person
has looked at every flagged record (app/api/routes/documents.py).
"""

import asyncio
import base64
import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from app.core.config import LLMProvider, get_settings
from app.core.db import query, query_one, transaction
from app.core.tenancy import current_code, current_tenant
from app.services import pii
from app.services.legacy_fonts import kruti_to_unicode, looks_like_krutidev
from app.services.llm import LLMError, complete_json

log = logging.getLogger(__name__)

DOC_TYPES = ('VOTER_ROLL', 'FORM20', 'TABLE')
# Voter rolls and plain tables (beneficiary lists…) hold personal data: stored encrypted, and sent to a cloud
# model only when the office allows it (AI_CLOUD_FOR_CITIZEN_DATA). Form 20 has only candidates and counts.
PERSONAL = {'VOTER_ROLL', 'TABLE'}
STRIPS = {'VOTER_ROLL': 3, 'FORM20': 1, 'TABLE': 1}
# Rough tokens per call, for the estimate shown before reading (a picture strip, or a page of text, and the answer)
EST_TOKENS_IN = {'IMAGE': 1800, 'TEXT': 1500, 'LEGACY': 1500}
EST_TOKENS_OUT = {'VOTER_ROLL': 1400, 'FORM20': 2500, 'TABLE': 2500}

_DIGITS = str.maketrans('०१२३४५६७८९', '0123456789')
_DEVANAGARI = re.compile(r'[ऀ-ॿ]')
EPIC = re.compile(r'^[A-Z]{3}[0-9]{7}$')
OLD_EPIC = re.compile(r'^[A-Z]{2}/\d{1,3}/\d{1,4}/\d{1,7}$')


# ------------------------------------------------------------------ the PDF

def documents_dir() -> Path:
    path = current_tenant().documents_dir.resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def open_pdf(stored_name: str) -> pymupdf.Document:
    return pymupdf.open(documents_dir() / stored_name)


def page_route(page: pymupdf.Page) -> tuple[str, str | None]:
    """('TEXT' | 'LEGACY' | 'IMAGE', usable text)."""
    text = page.get_text('text') or ''
    letters = sum(ch.isalnum() for ch in text)
    if letters < 40:
        return 'IMAGE', None
    # Fonts without a Unicode map give replacement or private-use characters: read the picture instead
    junk = sum(ch == '�' or '' <= ch <= '' or (ord(ch) < 32 and ch not in '\n\t ') for ch in text)
    if junk > letters * 0.05:
        return 'IMAGE', None
    if not _DEVANAGARI.search(text) and looks_like_krutidev([line for line in text.splitlines() if line.strip()]):
        return 'LEGACY', '\n'.join(kruti_to_unicode(line) for line in text.splitlines())
    return 'TEXT', text


def strips(page: pymupdf.Page, count: int) -> list[pymupdf.Rect]:
    """Cut a page into `count` horizontal strips, at white gaps or ruled lines near the even cut points, so a cut
    never runs through a row of boxes. Strips overlap a little when no clean cut is found."""
    rect = page.rect
    if count <= 1:
        return [rect]
    pix = page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY)
    w, h, samples = pix.width, pix.height, pix.samples
    blank, ruled = [], []
    for y in range(h):
        dark = sum(1 for b in samples[y * w:(y + 1) * w] if b < 140)
        if dark <= w * 0.01:  # thin box borders and scan specks still count as white
            blank.append(y)
        elif dark >= w * 0.5:
            ruled.append(y)

    def middles(rows: list[int], min_height: int) -> list[float]:
        """Centre of each run of consecutive rows at least min_height tall."""
        out, start = [], None
        for i, y in enumerate(rows):
            if start is None:
                start = y
            if i + 1 == len(rows) or rows[i + 1] != y + 1:
                if y - start + 1 >= min_height:
                    out.append((start + y) / 2)
                start = None
        return out

    # Best cut: a white band at least 6 pt tall (between rows of boxes, or the empty foot of a box; never the
    # space between two lines of text). Next best: a ruled line shared by two rows of boxes.
    gaps, lines = middles(blank, 6), middles(ruled, 1)
    scale = rect.height / h
    cuts, window = [], h / (2 * count)
    for k in range(1, count):
        target = h * k / count
        near = [y for y in gaps if abs(y - target) <= window] or [y for y in lines if abs(y - target) <= window]
        cuts.append(min(near, key=lambda y: abs(y - target)) if near else None)
    out, top = [], 0.0
    overlap = rect.height * 0.06
    for cut in cuts:
        if cut is None:
            bottom = top + rect.height / count
            out.append(pymupdf.Rect(0, max(0, top - overlap), rect.width, min(rect.height, bottom + overlap)))
            top = bottom
        else:
            out.append(pymupdf.Rect(0, top, rect.width, cut * scale))
            top = cut * scale
    out.append(pymupdf.Rect(0, top, rect.width, rect.height))
    return [r for r in out if r.height > 20]


def picture(page: pymupdf.Page, clip: pymupdf.Rect, dpi: int) -> str:
    png = page.get_pixmap(dpi=dpi, clip=clip, colorspace=pymupdf.csGRAY).tobytes('png')
    return 'data:image/png;base64,' + base64.b64encode(png).decode()


# ------------------------------------------------------------------ what the model is asked

_COPY_RULES = """Copy exactly what is printed. Never guess, never fill a field from another box or row, never
translate names. A field that is missing or cannot be read is null. Digits may be Devanagari (०-९) or English;
copy them as English digits. Reply with JSON only."""

PROMPTS = {
    'VOTER_ROLL': f"""You copy text from a picture of (part of) a page of an Indian electoral roll (मतदार यादी),
usually in Marathi. {_COPY_RULES}
{{"page_kind": "voters" | "cover" | "other",
  "header": {{"ac": "<assembly constituency as printed, or null>", "part_no": <part number or null>,
             "section": "<section / village printed at the top, or null>"}},
  "totals": {{"male": <int>, "female": <int>, "third_gender": <int>, "total": <int>}} or null,
  "voters": [{{"serial": <int>, "epic": "<EPIC / ID card number>", "name": "<name>",
              "relation_label": "<the label printed before the relative's name, e.g. वडिलांचे नाव, पतीचे नाव>",
              "relative_name": "<relative's name>", "house_no": "<house number as printed>", "age": <int>,
              "gender_label": "<as printed after लिंग / Gender, e.g. पुरुष, स्त्री>",
              "deleted": <true if the box is crossed out or marked deleted / वगळले>,
              "partial": <true if the box is cut off at the top or bottom edge of the picture>}}]}}
- List every voter box in the picture, left to right, then top to bottom. Do not skip any box.
- "totals" only when the page prints the number of electors (men, women, third gender, total), else null.""",

    'FORM20': f"""You copy a Form 20 (booth-wise final result sheet of an Indian election) from a picture or text
of one page. {_COPY_RULES}
{{"page_kind": "results" | "other",
  "candidates": ["<candidate column headings, left to right, as printed; not NOTA or totals>"],
  "rows": [{{"kind": "booth" | "postal" | "total" | "other", "serial": <int or null>,
            "booth_no": "<polling station number as printed, e.g. 12 or 12A>",
            "votes": [<votes for each candidate column, in the same order as candidates>],
            "total_valid": <int or null>, "rejected": <int or null>, "nota": <int or null>,
            "total": <int or null>, "tendered": <int or null>}}]}}
- One entry per printed row. kind "postal" for postal ballots, "total" for a total row.
- votes must have exactly one number per candidate column.""",

    'TABLE': f"""You copy a table from a picture or text of one page of a document. {_COPY_RULES}
{{"page_kind": "table" | "other",
  "title": "<title printed above the table, or null>",
  "columns": ["<column headings, left to right, as printed>"],
  "rows": [["<cell text, one per column, in order>"]]}}
- One entry per printed row of data (not the heading row). Every row has exactly one cell per column.""",
}


def providers_for(doc_type: str) -> list[LLMProvider]:
    settings = get_settings()
    return settings.citizen_data_providers if doc_type in PERSONAL else settings.providers


def cost_inr(tokens_in: int, tokens_out: int) -> float:
    s = get_settings()
    return round((tokens_in * s.doc_price_in_usd_per_m + tokens_out * s.doc_price_out_usd_per_m) / 1e6 * s.usd_to_inr, 2)


def estimate(doc_type: str, routes: Counter, double_check: bool) -> dict:
    """Calls, tokens and rupees for reading, if the first provider is a cloud one."""
    calls = tokens_in = tokens_out = 0
    for route, pages in routes.items():
        per_page = STRIPS[doc_type] if route == 'IMAGE' else 1
        reads = 2 if double_check and route == 'IMAGE' else 1
        n = pages * per_page * reads
        calls += n
        tokens_in += n * EST_TOKENS_IN[route]
        tokens_out += n * EST_TOKENS_OUT[doc_type] // per_page
    providers = providers_for(doc_type)
    cloud = bool(providers) and not providers[0].private
    return {'calls': calls, 'tokensIn': tokens_in, 'tokensOut': tokens_out,
            'costInr': cost_inr(tokens_in, tokens_out) if cloud else 0.0,
            'provider': providers[0].name if providers else None,
            'private': not cloud}


# ------------------------------------------------------------------ cleaning what the model copied

def _int(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    digits = re.sub(r'[^0-9]', '', str(value).translate(_DIGITS))
    return int(digits) if digits else None


def _text(value) -> str | None:
    if value is None:
        return None
    text = ' '.join(str(value).translate(_DIGITS).split())
    # Models sometimes write the word instead of a JSON null
    return None if not text or text.lower() in ('null', 'none', 'n/a') else text


def relation_of(label: str | None) -> str | None:
    label = (label or '').lower()
    if 'वडील' in label or 'वडिल' in label or 'पिता' in label or 'father' in label:
        return 'FATHER'
    if 'पती' in label or 'husband' in label:
        return 'HUSBAND'
    if 'आई' in label or 'माता' in label or 'mother' in label:
        return 'MOTHER'
    if 'इतर' in label or 'other' in label:
        return 'OTHER'
    return None


def gender_of(label: str | None) -> str | None:
    label = (label or '').strip().lower()
    if not label:
        return None
    if 'स्त्री' in label or 'महिला' in label or label.startswith('f') or 'female' in label:
        return 'F'
    if 'पुरुष' in label or label.startswith('m') or 'male' in label:
        return 'M'
    if 'तृतीय' in label or 'इतर' in label or label.startswith('t') or 'third' in label:
        return 'T'
    return None


def clean_voter(raw: dict) -> dict:
    epic = _text(raw.get('epic'))
    return {
        'serial': _int(raw.get('serial')),
        'epic': epic.replace(' ', '').upper() if epic else None,
        'name': _text(raw.get('name')),
        'relation': relation_of(raw.get('relation_label')),
        'relationLabel': _text(raw.get('relation_label')),
        'relativeName': _text(raw.get('relative_name')),
        'houseNo': _text(raw.get('house_no')),
        'age': _int(raw.get('age')),
        'gender': gender_of(raw.get('gender_label')),
        'deleted': bool(raw.get('deleted')),
        'partial': bool(raw.get('partial')),
    }


def voter_problems(r: dict) -> list[str]:
    problems = []
    if r['serial'] is None:
        problems.append('Serial number missing')
    if not r['name']:
        problems.append('Name missing')
    if not r['epic']:
        problems.append('EPIC number missing')
    elif OLD_EPIC.match(r['epic']):
        problems.append('EPIC number in the old format: check it')
    elif not EPIC.match(r['epic']):
        problems.append('EPIC number not in the form ABC1234567')
    if r['age'] is None or not 18 <= r['age'] <= 120:
        problems.append('Age missing or outside 18-120')
    if r['gender'] is None:
        problems.append('Gender not read')
    if r['relation'] is None:
        problems.append('Relation (father / husband…) not read')
    if not r['relativeName']:
        problems.append("Relative's name missing")
    if not r['houseNo']:
        # Every box prints one; when it is missing the model has often shifted it into the age
        problems.append('House number missing (check the age too)')
    if r['partial']:
        problems.append('Box cut off at the edge of the picture')
    return problems


def clean_form20_row(raw: dict, columns: int) -> dict:
    votes = [_int(v) for v in (raw.get('votes') or [])]
    kind = raw.get('kind') if raw.get('kind') in ('booth', 'postal', 'total', 'other') else 'other'
    return {
        'kind': kind, 'serial': _int(raw.get('serial')),
        'boothNo': (_text(raw.get('booth_no')) or '').replace(' ', '').upper() or None,
        'votes': votes, 'columns': columns,
        'totalValid': _int(raw.get('total_valid')), 'rejected': _int(raw.get('rejected')),
        'nota': _int(raw.get('nota')), 'total': _int(raw.get('total')), 'tendered': _int(raw.get('tendered')),
    }


def form20_problems(r: dict) -> list[str]:
    problems = []
    if r['kind'] == 'booth' and not r['boothNo']:
        problems.append('Polling station number missing')
    if len(r['votes']) != r['columns'] or any(v is None for v in r['votes']):
        problems.append(f"{len(r['votes'])} vote figures for {r['columns']} candidates")
        return problems
    total_votes, nota, valid = sum(r['votes']), r['nota'] or 0, r['totalValid']
    if valid is not None and total_votes not in (valid, valid - nota):
        problems.append(f'Candidate votes add up to {total_votes}, the sheet says {valid} valid')
    if r['total'] is not None and valid is not None:
        rejected = r['rejected'] or 0
        if r['total'] not in (valid + rejected + nota, valid + rejected, valid + nota, valid):
            problems.append(f"Total {r['total']} does not match valid {valid} + rejected {rejected} + NOTA {nota}")
    return problems


def clean_table_row(raw: list, columns: int) -> dict:
    cells = [_text(c) for c in (raw if isinstance(raw, list) else [])]
    return {'cells': cells, 'columns': columns}


def table_problems(r: dict) -> list[str]:
    return [] if len(r['cells']) == r['columns'] else [f"{len(r['cells'])} cells for {r['columns']} columns"]


# ------------------------------------------------------------------ reading a page

@dataclass
class PageResult:
    kind: str = 'other'
    header: dict = field(default_factory=dict)
    records: list[dict] = field(default_factory=list)
    provider: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    cloud_in: int = 0
    cloud_out: int = 0

    def add_usage(self, reply) -> None:
        self.provider = f'{reply.provider} ({reply.model})'
        self.tokens_in += reply.tokens_in
        self.tokens_out += reply.tokens_out
        if not reply.private:
            self.cloud_in += reply.tokens_in
            self.cloud_out += reply.tokens_out


async def _ask(doc_type: str, content: list[dict] | str, providers: list[LLMProvider]):
    s = get_settings()
    timeout = s.timeout_for(providers) * 2  # a page is a long answer
    messages = [{'role': 'system', 'content': PROMPTS[doc_type]}, {'role': 'user', 'content': content}]
    return await complete_json(providers, messages, max_tokens=8000, timeout=timeout,
                               reasoning_effort=s.doc_reasoning_effort)


def _image_part(url: str, label: str) -> list[dict]:
    return [{'type': 'text', 'text': label}, {'type': 'image_url', 'image_url': {'url': url}}]


def _merge_voters(found: dict[int, dict], unnumbered: list[dict], items: list[dict]) -> None:
    """Keep one record per serial; a whole box beats one cut at a strip's edge."""
    for raw in items:
        r = clean_voter(raw)
        if r['serial'] is None:
            unnumbered.append(r)
        elif r['serial'] not in found or (found[r['serial']]['partial'] and not r['partial']):
            found[r['serial']] = r


VOTER_FIELDS = ('serial', 'epic', 'name', 'relation', 'relationLabel', 'relativeName', 'houseNo', 'age', 'gender')


def split_box_pairs(records: list[dict]) -> list[tuple[int, int]]:
    """One page's voters, in reading order: boxes the strip cut went through come back as two halves, the top with
    the serial and EPIC but no name, the bottom with the name, relative, age and gender but no serial. When a page
    has as many top halves as bottom halves they belong together in order (left to right, strip by strip).
    Returns (top, bottom) index pairs; none when the halves do not add up."""
    heads = [i for i, r in enumerate(records)
             if r.get('partial') and r.get('serial') is not None and not r.get('name')]
    tails = [i for i, r in enumerate(records) if r.get('partial') and r.get('serial') is None and r.get('name')]
    return list(zip(heads, tails)) if heads and len(heads) == len(tails) else []


def merge_halves(head: dict, tail: dict) -> dict:
    """One voter from the two halves of a box: serial and EPIC from the top, anything else from whichever half has
    it."""
    joined = dict(tail)
    for key in VOTER_FIELDS:
        first, second = (head, tail) if key in ('serial', 'epic') else (tail, head)
        joined[key] = first.get(key) if first.get(key) not in (None, '') else second.get(key)
    joined['deleted'] = bool(head.get('deleted') or tail.get('deleted'))
    joined['partial'] = False
    joined['joined'] = True
    return joined


def join_split_boxes(records: list[dict]) -> tuple[list[dict], int]:
    """The page's voters with each split box joined into one voter (in the top half's place)."""
    pairs = split_box_pairs(records)
    out = list(records)
    for h, t in pairs:
        out[h] = merge_halves(records[h], records[t])
    drop = {t for _, t in pairs}
    return [r for i, r in enumerate(out) if i not in drop], len(pairs)


COMPARED = {'VOTER_ROLL': ('epic', 'name', 'relativeName', 'houseNo', 'age', 'gender'),
            'FORM20': ('votes', 'totalValid', 'rejected', 'nota', 'total')}


def _differences(a: dict, b: dict, doc_type: str) -> list[str]:
    return [f for f in COMPARED.get(doc_type, ()) if a.get(f) != b.get(f)]


async def read_page(doc_type: str, page: pymupdf.Page, route: str, text: str | None, double_check: bool,
                    providers: list[LLMProvider]) -> PageResult:
    s = get_settings()
    result = PageResult()

    async def read(dpi: int) -> list[dict]:
        """The model's answers for the page: one per strip (pictures) or one for the text."""
        if route != 'IMAGE':
            reply = await _ask(doc_type, f'Page {page.number + 1}:\n\n{text}', providers)
            result.add_usage(reply)
            return [reply.data]
        answers = []
        parts = strips(page, STRIPS[doc_type])
        for i, clip in enumerate(parts, 1):
            label = f'Page {page.number + 1}, part {i} of {len(parts)}, top to bottom.'
            reply = await _ask(doc_type, _image_part(picture(page, clip, dpi), label), providers)
            result.add_usage(reply)
            answers.append(reply.data)
        return answers

    first = await read(s.doc_dpi)
    second = await read(s.doc_check_dpi) if double_check and route == 'IMAGE' else None

    kinds = Counter(str(a.get('page_kind') or 'other') for a in first)
    result.kind = 'COVER' if kinds.get('cover') else ('OTHER' if set(kinds) <= {'other'} else 'DATA')

    if doc_type == 'VOTER_ROLL':
        found, unnumbered = {}, []
        for a in first:
            _merge_voters(found, unnumbered, a.get('voters') or [])
            header = a.get('header') or {}
            for key, value in (('ac', _text(header.get('ac'))), ('partNo', _int(header.get('part_no'))),
                               ('section', _text(header.get('section')))):
                if value is not None and key not in result.header:
                    result.header[key] = value
            if a.get('totals'):
                result.header['totals'] = {k: _int(v) for k, v in a['totals'].items()}
        records, _ = join_split_boxes([found[k] for k in sorted(found)] + unnumbered)
        if second is not None:
            again, _ = {}, []
            for a in second:
                _merge_voters(again, _, a.get('voters') or [])
            for r in records:
                other = again.get(r['serial'])
                if other is None:
                    r['secondReading'] = None
                else:
                    diff = _differences(r, other, doc_type)
                    if diff:
                        r['secondReading'] = {f: other.get(f) for f in diff}
        result.records = records

    elif doc_type == 'FORM20':
        for a in first:
            candidates = [_text(c) for c in (a.get('candidates') or []) if _text(c)]
            if candidates and 'candidates' not in result.header:
                result.header['candidates'] = candidates
            columns = len(candidates or result.header.get('candidates') or [])
            result.records += [clean_form20_row(r, columns) for r in (a.get('rows') or []) if isinstance(r, dict)]
        if second is not None:
            again = {(r['kind'], r['boothNo']): r for a in second for r in
                     (clean_form20_row(x, len(result.header.get('candidates') or [])) for x in (a.get('rows') or [])
                      if isinstance(x, dict))}
            for r in result.records:
                other = again.get((r['kind'], r['boothNo']))
                diff = _differences(r, other, doc_type) if other else []
                if other is None:
                    r['secondReading'] = None
                elif diff:
                    r['secondReading'] = {f: other.get(f) for f in diff}

    else:
        for a in first:
            columns = [_text(c) or '' for c in (a.get('columns') or [])]
            if columns and 'columns' not in result.header:
                result.header['columns'] = columns
                result.header['title'] = _text(a.get('title'))
            width = len(columns or result.header.get('columns') or [])
            result.records += [clean_table_row(r, width) for r in (a.get('rows') or [])]
    return result


def record_problems(doc_type: str, r: dict) -> list[str]:
    problems = (voter_problems(r) if doc_type == 'VOTER_ROLL' else
                form20_problems(r) if doc_type == 'FORM20' else table_problems(r))
    if 'secondReading' in r:
        if r['secondReading'] is None:
            problems.append('Not found in the second reading')
        else:
            problems.append('Second reading differs: ' + ', '.join(r['secondReading']))
    return problems


# ------------------------------------------------------------------ storing

def seal(doc_type: str, data: dict) -> str:
    return pii.seal_json(data) if doc_type in PERSONAL else json.dumps(data, ensure_ascii=False)


def save_page(batch_id: int, doc_type: str, page_no: int, result: PageResult) -> None:
    s = get_settings()
    with transaction() as cur:
        cur.execute('DELETE FROM dbo.doc_record WHERE batch_id = ? AND page_no = ?', batch_id, page_no)
        for seq, r in enumerate(result.records, 1):
            problems = record_problems(doc_type, r)
            cur.execute("""INSERT INTO dbo.doc_record (batch_id, page_no, seq, data, problems, status)
                           VALUES (?, ?, ?, ?, ?, ?)""", batch_id, page_no, seq, seal(doc_type, r),
                        json.dumps(problems, ensure_ascii=False) if problems else None,
                        'CHECK' if problems else 'OK')
        cur.execute("""UPDATE dbo.doc_page SET status = 'DONE', kind = ?, header = ?, provider = ?, tries = tries + 1,
                              error = NULL, read_at = SYSUTCDATETIME()
                       WHERE batch_id = ? AND page_no = ?""",
                    result.kind, json.dumps(result.header, ensure_ascii=False), result.provider, batch_id, page_no)
        cur.execute("""UPDATE dbo.doc_batch SET tokens_in = tokens_in + ?, tokens_out = tokens_out + ?,
                              cost_inr = cost_inr + ? WHERE batch_id = ?""",
                    result.tokens_in, result.tokens_out,
                    (result.cloud_in * s.doc_price_in_usd_per_m + result.cloud_out * s.doc_price_out_usd_per_m)
                    / 1e6 * s.usd_to_inr, batch_id)


def page_failed(batch_id: int, page_no: int, message: str) -> None:
    with transaction() as cur:
        cur.execute("""UPDATE dbo.doc_page SET status = 'FAILED', tries = tries + 1, error = ?
                       WHERE batch_id = ? AND page_no = ?""", message[:500], batch_id, page_no)


def load_records(batch_id: int, doc_type: str) -> list[dict]:
    rows = query("""SELECT record_id, page_no, seq, data, problems, status, edited_by FROM dbo.doc_record
                    WHERE batch_id = ? ORDER BY page_no, seq""", batch_id)
    for row in rows:
        row['data'] = pii.open_json(row['data'])
        row['problems'] = json.loads(row['problems']) if row['problems'] else []
    return rows


# ------------------------------------------------------------------ checks over the whole document

def _join_stored(batch_id: int) -> int:
    """Joins split boxes in a roll read before join_split_boxes existed: the top half's record becomes the whole
    voter, the bottom half's record goes. Records a person corrected or left out stay as they are; a half only
    accepted as read (unchanged, still cut off) is joined all the same, since half a voter cannot be saved.
    Returns how many voters were joined."""
    records = [r for r in load_records(batch_id, 'VOTER_ROLL') if r['status'] != 'SKIP' and (
        not r['edited_by'] or (r['status'] == 'OK' and r['data'].get('partial')))]
    by_page: dict[int, list[dict]] = {}
    for r in records:
        by_page.setdefault(r['page_no'], []).append(r)
    total = 0
    with transaction() as cur:
        for page_records in by_page.values():
            for h, t in split_box_pairs([r['data'] for r in page_records]):
                head, tail = page_records[h], page_records[t]
                # The joined voter is a new reading: checked again, not carrying a decision made on half of it
                cur.execute('UPDATE dbo.doc_record SET data = ?, edited_by = NULL, edited_at = NULL WHERE record_id = ?',
                            seal('VOTER_ROLL', merge_halves(head['data'], tail['data'])), head['record_id'])
                cur.execute('DELETE FROM dbo.doc_record WHERE record_id = ?', tail['record_id'])
                total += 1
    if total:
        log.info('document %s: %s split voter boxes joined', batch_id, total)
    return total


def page_sections(pages: list[dict]) -> dict[int, str | None]:
    """The section printed on each page; a page without one continues the section of the page before it."""
    out: dict[int, str | None] = {}
    current = None
    for p in sorted(pages, key=lambda p: p['page_no']):
        header = json.loads(p['header']) if p.get('header') else {}
        if p.get('kind') == 'DATA' and header.get('section'):
            current = header['section']
        out[p['page_no']] = current
    return out


def check_batch(batch_id: int) -> dict:
    """Problems that only show across pages (repeated or missing serials, totals), written to each record and
    summed up in doc_batch.summary. Records a person already corrected keep their status."""
    batch = query_one('SELECT doc_type, election_id FROM dbo.doc_batch WHERE batch_id = ?', batch_id)
    doc_type = batch['doc_type']
    if doc_type == 'VOTER_ROLL':
        _join_stored(batch_id)  # halves of split boxes become whole voters before the checks
    records = load_records(batch_id, doc_type)
    pages = query('SELECT page_no, status, kind, header FROM dbo.doc_page WHERE batch_id = ? ORDER BY page_no',
                  batch_id)
    headers = [json.loads(p['header']) for p in pages if p['header']]
    extra: dict[int, list[str]] = {}
    summary: dict = {'records': len(records), 'pagesFailed': sum(p['status'] == 'FAILED' for p in pages),
                     'pagesPending': sum(p['status'] == 'PENDING' for p in pages), 'checks': []}

    def check(name: str, ok: bool, detail: str) -> None:
        summary['checks'].append({'name': name, 'ok': ok, 'detail': detail})

    if doc_type == 'VOTER_ROLL':
        live = [r for r in records if r['status'] != 'SKIP']
        by_serial: dict[int, list[dict]] = {}
        by_epic: dict[str, list[dict]] = {}
        for r in live:
            if r['data']['serial'] is not None:
                by_serial.setdefault(r['data']['serial'], []).append(r)
            if r['data']['epic']:
                by_epic.setdefault(r['data']['epic'], []).append(r)
        for serial, rs in by_serial.items():
            if len(rs) > 1:
                for r in rs:
                    extra.setdefault(r['record_id'], []).append(f'Serial {serial} appears {len(rs)} times')
        for epic, rs in by_epic.items():
            if len(rs) > 1:
                for r in rs:
                    extra.setdefault(r['record_id'], []).append(f'EPIC {epic} appears {len(rs)} times')
        serials = sorted(by_serial)
        missing = [n for n in range(serials[0], serials[-1] + 1) if n not in by_serial] if serials else []
        check('Serial numbers run without gaps', not missing,
              f'{len(serials)} serials from {serials[0]} to {serials[-1]}' + (
                  f'; missing: {", ".join(map(str, missing[:40]))}' + ('…' if len(missing) > 40 else '')
                  if missing else '') if serials else 'No serial numbers read')
        totals = next((h['totals'] for h in headers if h.get('totals') and h['totals'].get('total')), None)
        voters = [r for r in live if not r['data']['deleted']]
        if totals:
            counted = Counter(r['data']['gender'] for r in voters)
            check('Voters match the total printed on the roll', totals['total'] == len(voters),
                  f"printed {totals['total']}, read {len(voters)}")
            if totals.get('male') is not None and totals.get('female') is not None:
                check('Men and women match the printed counts',
                      totals['male'] == counted['M'] and totals['female'] == counted['F'],
                      f"printed {totals['male']} men / {totals['female']} women, read {counted['M']} / {counted['F']}")
        else:
            check('Voters match the total printed on the roll', False,
                  'No page with the printed number of electors was found; check the count by hand')
        parts = Counter(h['partNo'] for h in headers if h.get('partNo'))
        summary['partNo'] = parts.most_common(1)[0][0] if parts else None
        check('Part number read the same on every page', len(parts) == 1,
              ('read as ' + ', '.join(f'{p} ({n} pages)' for p, n in parts.most_common())) if parts
              else 'not read: enter it before saving')
        sections = [h['section'] for h in headers if h.get('section')]
        summary['section'] = Counter(sections).most_common(1)[0][0] if sections else None
        # Voters per section (from the section printed on each voter's page), as they will be saved
        by_page = page_sections(pages)
        per_section = Counter(by_page.get(r['page_no']) or summary['section'] for r in voters)
        summary['sections'] = [{'name': name, 'voters': n} for name, n in per_section.most_common() if name]
        summary['joined'] = sum(1 for r in live if r['data'].get('joined'))

    elif doc_type == 'FORM20':
        lists = Counter(tuple(h['candidates']) for h in headers if h.get('candidates'))
        candidates = list(lists.most_common(1)[0][0]) if lists else []
        summary['candidates'] = candidates
        if len(lists) > 1:
            check('Same candidate columns on every page', False,
                  f'{len(lists)} different column headings read; the most common is used')
        booths = [r for r in records if r['status'] != 'SKIP' and r['data']['kind'] in ('booth', 'postal')]
        seen = Counter((r['data']['kind'], r['data']['boothNo']) for r in booths)
        for r in booths:
            key = (r['data']['kind'], r['data']['boothNo'])
            if seen[key] > 1:
                extra.setdefault(r['record_id'], []).append(f'Polling station {key[1]} appears {seen[key]} times')
        sums = [0] * len(candidates)
        nota = 0
        for r in booths:
            if len(r['data']['votes']) == len(candidates):
                sums = [a + (b or 0) for a, b in zip(sums, r['data']['votes'])]
                nota += r['data']['nota'] or 0
        summary['columnTotals'] = sums
        summary['notaTotal'] = nota
        summary['booths'] = sum(1 for r in booths if r['data']['kind'] == 'booth')
        total_row = next((r['data'] for r in records if r['data']['kind'] == 'total'
                          and len(r['data']['votes']) == len(candidates)), None)
        if total_row:
            check("Booth rows add up to the sheet's total row", total_row['votes'] == sums,
                  'per candidate: ' + ', '.join(f'{a} vs {b}' for a, b in zip(sums, total_row['votes'])))
        summary['mapping'] = suggest_mapping(batch['election_id'], sums) if batch['election_id'] else []
        if batch['election_id'] and summary['mapping']:
            matched = [m for m in summary['mapping'] if m['position'] is not None]
            exact = [m for m in matched if m['votes'] == m['resultVotes']]
            check('Candidate totals match the declared result', len(exact) == len(candidates) and candidates != [],
                  f'{len(exact)} of {len(candidates)} candidate columns add up exactly to the result in Election '
                  'history')

    else:
        widths = Counter(len(json.loads(p['header'])['columns']) for p in pages
                         if p['header'] and json.loads(p['header']).get('columns'))
        check('Same columns on every page', len(widths) <= 1, f'{len(widths)} different column counts')
        columns = next((h['columns'] for h in headers if h.get('columns')), [])
        summary['columns'] = columns

    with transaction() as cur:
        for r in records:
            problems = record_problems(doc_type, r['data']) + extra.get(r['record_id'], [])
            # A person's decision stands (corrected, left out, or accepted as it is)
            status = r['status'] if r['edited_by'] else ('CHECK' if problems else 'OK')
            cur.execute('UPDATE dbo.doc_record SET problems = ?, status = ? WHERE record_id = ?',
                        json.dumps(problems, ensure_ascii=False) if problems else None, status, r['record_id'])
        counts = Counter()
        cur.execute('SELECT status, COUNT(*) FROM dbo.doc_record WHERE batch_id = ? GROUP BY status', batch_id)
        for status, n in cur.fetchall():
            counts[status] = n
        summary['toCheck'] = counts['CHECK']
        summary['statusCounts'] = dict(counts)
        cur.execute('UPDATE dbo.doc_batch SET summary = ? WHERE batch_id = ?',
                    json.dumps(summary, ensure_ascii=False), batch_id)
    return summary


def suggest_mapping(election_id: int, sums: list[int]) -> list[dict]:
    """Which candidate in Election history each Form 20 column is: the one whose declared votes are closest to the
    column's total (names may be in Marathi on the sheet and in English here)."""
    candidates = query("""SELECT position, candidate_name, votes FROM dbo.election_candidate
                          WHERE election_id = ? AND candidate_name NOT LIKE 'None of the Above%' ORDER BY position""",
                       election_id)
    free = {c['position']: c for c in candidates}
    out = []
    for i, total in sorted(enumerate(sums), key=lambda x: -x[1]):
        best = min(free.values(), key=lambda c: abs(c['votes'] - total), default=None)
        if best is not None and abs(best['votes'] - total) <= max(50, best['votes'] * 0.05):
            del free[best['position']]
            out.append({'column': i, 'votes': total, 'position': best['position'],
                        'resultName': best['candidate_name'], 'resultVotes': best['votes']})
        else:
            out.append({'column': i, 'votes': total, 'position': None, 'resultName': None, 'resultVotes': None})
    return sorted(out, key=lambda m: m['column'])


# ------------------------------------------------------------------ reading a whole document

_running: set[tuple[str, int]] = set()  # (office code, batch): batch numbers repeat between offices


def is_running(batch_id: int) -> bool:
    return (current_code(), batch_id) in _running


async def read_batch(batch_id: int, pages: list[int] | None = None) -> None:
    """Read the batch's pending (or the given) pages, a few at a time, then run the document checks.
    Runs in the API process; stops between pages when the batch status is set to STOPPED."""
    if (current_code(), batch_id) in _running:
        return
    _running.add((current_code(), batch_id))
    try:
        batch = await asyncio.to_thread(query_one, 'SELECT * FROM dbo.doc_batch WHERE batch_id = ?', batch_id)
        doc_type, double_check = batch['doc_type'], bool(batch['double_check'])
        providers = providers_for(doc_type)
        todo = pages or [p['page_no'] for p in await asyncio.to_thread(
            query, "SELECT page_no FROM dbo.doc_page WHERE batch_id = ? AND status <> 'DONE' ORDER BY page_no",
            batch_id)]
        parallel = 1 if not providers or providers[0].private else max(1, get_settings().doc_cloud_parallel)
        gate = asyncio.Semaphore(parallel)
        doc = await asyncio.to_thread(open_pdf, batch['stored_name'])

        async def one(page_no: int) -> None:
            async with gate:
                status = await asyncio.to_thread(
                    query_one, 'SELECT status FROM dbo.doc_batch WHERE batch_id = ?', batch_id)
                if status['status'] == 'STOPPED':
                    return
                page = doc[page_no - 1]
                route, text = await asyncio.to_thread(page_route, page)
                try:
                    result = await read_page(doc_type, page, route, text, double_check, providers)
                    if route != 'IMAGE' and result.kind == 'DATA' and not result.records:
                        # Text layer read to nothing: try the picture instead
                        result = await read_page(doc_type, page, 'IMAGE', None, double_check, providers)
                    await asyncio.to_thread(save_page, batch_id, doc_type, page_no, result)
                except (LLMError, ValueError, KeyError, TypeError, AttributeError) as error:
                    log.warning('document %s page %s: %s', batch_id, page_no, error)
                    await asyncio.to_thread(page_failed, batch_id, page_no, str(error))

        try:
            await asyncio.gather(*(one(n) for n in todo))
        finally:
            doc.close()
        await asyncio.to_thread(check_batch, batch_id)
        await asyncio.to_thread(_finish, batch_id)
    except Exception as error:  # the batch must not stay READING forever
        log.exception('document %s failed', batch_id)
        await asyncio.to_thread(_finish, batch_id, str(error))
    finally:
        _running.discard((current_code(), batch_id))


def _finish(batch_id: int, error: str | None = None) -> None:
    with transaction() as cur:
        cur.execute("""UPDATE dbo.doc_batch SET status = CASE WHEN status = 'STOPPED' THEN 'STOPPED' ELSE 'READ' END,
                              finished_at = SYSUTCDATETIME(), error = ? WHERE batch_id = ?""",
                    error[:500] if error else None, batch_id)


def recover_interrupted() -> None:
    """At start-up, for every office: batches left READING by a stopped server can be resumed by the user."""
    def one() -> None:
        try:
            with transaction() as cur:
                cur.execute("UPDATE dbo.doc_batch SET status = 'STOPPED' WHERE status = 'READING'")
        except Exception:  # database not reachable yet: nothing to recover
            log.warning('could not check for interrupted document batches of office %s', current_code())

    from app.core.tenancy import for_each_tenant
    for_each_tenant(one, 'document recovery')
