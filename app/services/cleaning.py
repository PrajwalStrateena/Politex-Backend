"""
Cleaning for imported office registers (Marathi, Hindi and English).

- text:   Devanagari digits -> 0-9, zero-width space / BOM / soft hyphen removed, NBSP and
          line breaks -> space, double danda -> danda, repeated spaces collapsed, plus the
          find/replace rules in dbo.text_cleaning_rule. ZWJ/ZWNJ are kept (Marathi needs them).
          Same rules as dbo.fn_clean_indic_text, so the preview matches what is stored.
- mobile: +91 / 0 prefixes, spaces, dashes and Marathi digits -> 10 digits starting 6-9.
- dates:  dd/mm/yyyy, dd-mm-yy, dd.mm.yyyy, yyyy-mm-dd, "12 Dec 2026", Marathi digits,
          Excel date cells and Excel serial numbers. Day comes first, as in Indian registers.
- places: village / prabhag names matched to dbo.geo_node through dbo.geo_alias: exact, then
          the longest name found inside the text, then the closest spelling (fuzzy).
- category: a category column matched by name or code; otherwise suggested from the complaint
          text using each category's keywords.
"""

import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

from app.core.db import query
from app.core.tenancy import current_code

DEVANAGARI_DIGITS = str.maketrans('०१२३४५६७८९', '0123456789')
_INVISIBLE = dict.fromkeys(map(ord, '​﻿­'), None)
_CACHE_SECONDS = 300
_cache: dict[str, tuple[float, object]] = {}


def _cached(name: str, load):
    key = f'{current_code()}:{name}'  # masters differ between offices
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < _CACHE_SECONDS:
        return hit[1]
    value = load()
    _cache[key] = (time.monotonic(), value)
    return value


def reset_cache() -> None:
    _cache.clear()


# ------------------------------------------------------------------ text

def _rules() -> list[tuple[str, str]]:
    return _cached('rules', lambda: [(r['find_text'], r['replace_with']) for r in query(
        'SELECT find_text, replace_with FROM dbo.text_cleaning_rule WHERE active = 1 ORDER BY sort_order')])


def clean_text(value: object) -> str:
    if value is None:
        return ''
    text = unicodedata.normalize('NFC', str(value))
    text = text.translate(DEVANAGARI_DIGITS).translate(_INVISIBLE)
    text = text.replace(' ', ' ').replace('\t', ' ').replace('\r', ' ').replace('\n', ' ')
    for find, replace in _rules():
        text = text.replace(find, replace)
    text = re.sub(r' {2,}', ' ', text).replace(' ।', '।')
    return text.strip()


# ------------------------------------------------------------------ mobile

def clean_mobile(value: object) -> str | None:
    """10-digit Indian mobile, or None if the value is not one."""
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    digits = re.sub(r'\D', '', str(value).translate(DEVANAGARI_DIGITS))
    if len(digits) == 12 and digits.startswith('91'):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith('0'):
        digits = digits[1:]
    return digits if len(digits) == 10 and digits[0] in '6789' else None


# ------------------------------------------------------------------ dates

_MONTHS = {m: i + 1 for i, m in enumerate(
    ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
_MONTHS.update({'जानेवारी': 1, 'फेब्रुवारी': 2, 'मार्च': 3, 'एप्रिल': 4, 'मे': 5, 'जून': 6, 'जुलै': 7,
                'ऑगस्ट': 8, 'सप्टेंबर': 9, 'ऑक्टोबर': 10, 'नोव्हेंबर': 11, 'डिसेंबर': 12})


def parse_date(value: object, today: date | None = None) -> tuple[datetime | None, str | None]:
    """(datetime in India time, problem). Day-first, as Indian registers are written."""
    today = today or date.today()
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, 'No date'
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, date):
        result = datetime(value.year, value.month, value.day, 10, 0)
    elif isinstance(value, (int, float)) and 20000 < float(value) < 80000:
        # Excel serial date (days since 1899-12-30)
        result = datetime(1899, 12, 30) + timedelta(days=float(value))
        if result.hour == 0 and result.minute == 0:
            result = result.replace(hour=10)
    else:
        text = str(value).translate(DEVANAGARI_DIGITS).strip().lower()
        time_part = re.search(r'(\d{1,2}):(\d{2})(?::\d{2})?\s*(am|pm)?', text)
        hour, minute = 10, 0
        if time_part:
            hour, minute = int(time_part.group(1)), int(time_part.group(2))
            if time_part.group(3) == 'pm' and hour < 12:
                hour += 12
            if time_part.group(3) == 'am' and hour == 12:
                hour = 0
            text = text[:time_part.start()].strip()
        result = None
        m = re.fullmatch(r'(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})', text)
        if m:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        else:
            m = re.fullmatch(r'(\d{1,2})[-/. ](\d{1,2})[-/. ](\d{2,4})', text)
            if m:
                d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            else:
                m = re.fullmatch(r'(\d{1,2})[-/. ]+([^\d\s,./-]+)[-/., ]+(\d{2,4})', text)
                if not m or m.group(2)[:3] not in _MONTHS and m.group(2) not in _MONTHS:
                    return None, f'Date not understood: "{value}"'
                d, y = int(m.group(1)), int(m.group(3))
                mo = _MONTHS.get(m.group(2)[:3]) or _MONTHS[m.group(2)]
        if y < 100:
            y += 2000
        try:
            result = datetime(y, mo, d, hour, minute)
        except ValueError:
            return None, f'Not a real date: "{value}"'
    if result.date() > today + timedelta(days=1):
        return None, f'Date is in the future: {result:%d %b %Y}'
    if result.year < 2000:
        return None, f'Date looks wrong: {result:%d %b %Y}'
    return result, None


# ------------------------------------------------------------------ places

def _norm(text: str) -> str:
    """Lower case, Marathi digits, no punctuation, single spaces; 'bk'/'kh' and their Marathi forms unified."""
    text = clean_text(text).lower()
    text = re.sub(r'[.,()\-_/]+', ' ', text)
    text = re.sub(r'\b(budruk|bk|bu)\b', 'bk', text)
    text = re.sub(r'\b(khurd|kh|kd)\b', 'kh', text)
    text = text.replace('बुद्रुक', 'बु').replace('खुर्द', 'खु')
    return re.sub(r'\s+', ' ', text).strip()


@dataclass
class PlaceMatch:
    code: str | None
    name: str | None
    how: str  # exact | contains | fuzzy | none
    score: float = 0.0


def _places() -> dict[str, tuple[str, str]]:
    """normalised alias -> (geo code, display name), only places a complaint can point to."""
    def load():
        rows = query("""SELECT a.alias, g.code, g.name_en FROM dbo.geo_alias a
                        JOIN dbo.geo_node g ON g.code = a.geo_code AND g.active = 1
                        WHERE g.level_code IN ('village', 'prabhag', 'ulb', 'gp')
                        UNION
                        SELECT x.name, g.code, g.name_en FROM dbo.geo_node g
                        CROSS APPLY (VALUES (g.name_en), (g.name_mr), (g.name_hi)) x(name)
                        WHERE x.name IS NOT NULL AND g.active = 1
                          AND g.level_code IN ('village', 'prabhag', 'ulb', 'gp')""")
        out: dict[str, tuple[str, str]] = {}
        for r in rows:
            key = _norm(r['alias'])
            if len(key) >= 3:
                out.setdefault(key, (r['code'], r['name_en']))
        return out
    return _cached('places', load)


def match_place(value: object) -> PlaceMatch:
    text = _norm(str(value or ''))
    if not text:
        return PlaceMatch(None, None, 'none')
    places = _places()
    if text in places:
        code, name = places[text]
        return PlaceMatch(code, name, 'exact', 1.0)
    # A known name inside a longer text ("मु. पो. आश्वी खुर्द, ता. संगमनेर"); longest name wins
    inside = [(len(k), k) for k in places if len(k) >= 4 and re.search(rf'(?<!\w){re.escape(k)}(?!\w)', text)]
    if inside:
        key = max(inside)[1]
        code, name = places[key]
        return PlaceMatch(code, name, 'contains', 0.95)
    best, score = None, 0.0
    for key in places:
        s = SequenceMatcher(None, text, key).ratio()
        if s > score:
            best, score = key, s
    if best and score >= 0.84:
        code, name = places[best]
        return PlaceMatch(code, name, 'fuzzy', round(score, 2))
    return PlaceMatch(None, None, 'none', round(score, 2))


# ------------------------------------------------------------------ categories

def _categories() -> list[dict]:
    def load():
        rows = query("""SELECT code, name_en, name_mr, name_hi, keywords, default_department, default_priority
                        FROM dbo.complaint_category WHERE active = 1""")
        for r in rows:
            r['names'] = {_norm(n) for n in (r['code'], r['name_en'], r['name_mr'], r['name_hi']) if n}
            r['words'] = [_norm(k) for k in (r['keywords'] or '').split(',') if _norm(k)]
        return rows
    return _cached('categories', load)


def match_category(value: object) -> dict | None:
    """A category column: by code or name (English, Marathi, Hindi)."""
    text = _norm(str(value or ''))
    if not text:
        return None
    for c in _categories():
        if text in c['names']:
            return c
    for c in _categories():
        if any(n and (n in text or text in n) for n in c['names'] if len(n) >= 4):
            return c
    return None


def _has_word(text: str, word: str) -> bool:
    # English keywords must start a word ("dp" not inside "update"); Marathi ones may sit inside a
    # word, since Marathi adds endings to the word itself
    if word.isascii():
        return re.search(rf'(?<![a-z0-9]){re.escape(word)}', text) is not None
    return word in text


def suggest_category(text: str) -> tuple[dict | None, str | None]:
    """Category whose keywords appear most in the complaint text, and the keyword that decided it."""
    norm = _norm(text)
    best, hits, word = None, 0, None
    for c in _categories():
        found = [w for w in c['words'] if _has_word(norm, w)]
        if len(found) > hits:
            best, hits, word = c, len(found), found[0]
    return best, word


# ------------------------------------------------------------------ column mapping

FIELDS = {
    'description': ['तक्रार', 'तक्रारीचा तपशील', 'तक्रार तपशील', 'तक्रारीचे स्वरूप', 'विषय', 'तपशील', 'शिकायत',
                    'complaint', 'complaint details', 'details', 'description', 'subject', 'grievance', 'issue'],
    'receivedAt': ['दिनांक', 'तारीख', 'दि', 'आवक दिनांक', 'तक्रार दिनांक', 'date', 'complaint date', 'received',
                   'received on', 'inward date'],
    'citizenName': ['नाव', 'तक्रारदाराचे नाव', 'अर्जदाराचे नाव', 'नागरिकाचे नाव', 'तक्रारदार', 'अर्जदार', 'नाम',
                    'name', 'citizen', 'citizen name', 'applicant', 'complainant'],
    'citizenMobile': ['मोबाईल', 'मोबाइल', 'मोबाईल नंबर', 'मोबाईल क्रमांक', 'फोन', 'संपर्क', 'संपर्क क्रमांक',
                      'mobile', 'mobile no', 'mobile number', 'phone', 'contact', 'contact no'],
    'place': ['गाव', 'गावाचे नाव', 'ठिकाण', 'प्रभाग', 'वार्ड', 'गाव / प्रभाग', 'गांव', 'village', 'ward', 'place',
              'location', 'area'],
    'category': ['प्रकार', 'तक्रारीचा प्रकार', 'वर्गवारी', 'category', 'type', 'complaint type'],
}


def suggest_mapping(headers: list[str]) -> dict[str, str | None]:
    """Our field -> the file's column heading, from known English/Marathi/Hindi names."""
    normalised = {h: _norm(h) for h in headers}
    mapping: dict[str, str | None] = {}
    used: set[str] = set()
    for field, names in FIELDS.items():
        wanted = [_norm(n) for n in names]
        pick = next((h for h in headers if h not in used and normalised[h] in wanted), None)
        if pick is None:
            pick = next((h for h in headers if h not in used and any(
                w and len(w) >= 3 and w in normalised[h] for w in wanted)), None)
        mapping[field] = pick
        if pick:
            used.add(pick)
    return mapping
