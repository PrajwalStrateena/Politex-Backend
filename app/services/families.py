"""
Families: load the family list exported by the office's voter software into campaign.family.

The export ("MLABO Voter Address Family" report) has one row per family: family ID (the head's voter card number),
head of family, head's mobile, head's address, village and member counts. It is read straight from the PDF
(read_pdf, by column position: long cells wrap onto several lines) or from a CSV with the columns Family_ID,
Family_Head_Name, Head_Mobile, Village, Total_Members, Male, Female and optionally Head_Address.
Village names are the export's romanised Marathi ("SAMANAPUR", "VADAZARI BU", "SANGAMANER KHURD"); each is
matched to a village in dbo.geo_node by its name, its aliases or a close spelling. Spellings checked by hand are
kept as aliases (dbo.geo_alias) of the office's villages, not in this code, so it works for any constituency. Rows with no village
("OTHER", blank, "0", ".") are kept with no village so the totals still match the export.
The address names the locality inside the village (a vasti, wadi, mala, the gaothan or a landmark); locality()
takes the village name off it so families can be grouped village > locality > family.
"""

import bisect
import csv
import difflib
import re
from collections import Counter
from pathlib import Path

from app.core.db import query, transaction
from app.services import pii
from app.services.cleaning import clean_mobile

# Not a village: the export's catch-all and blanks
NO_VILLAGE = {'OTHER', '0', '.', ''}


def _key(name: str) -> str:
    """Spelling-proof key: Bu/Budruk/Bk and Khu/Khurd/Kd made equal, then the vowels and the usual
    romanisation variants (w/v, ee/i, z/j, sh/s…) folded."""
    s = name.lower()
    s = re.sub(r'\(.*?\)', ' ', s)
    s = re.sub(r'\b(budruk|bu|bk)\b\.?', ' bk ', s)
    s = re.sub(r'\b(khurd|khu|kh|kd)\b\.?', ' kh ', s)
    s = re.sub(r'[^a-z ]', ' ', s)
    for a, b in (('goan', 'gaon'), ('gaon', 'gav'), ('w', 'v'), ('ee', 'i'), ('oo', 'u'), ('kavthe', 'kauthe'),
                 ('kothe', 'kauthe'), ('ou', 'au'), ('z', 'j'), ('sh', 's'), ('ph', 'f'), ('dh', 'd'), ('th', 't'),
                 ('kh', 'k'), ('bh', 'b'), ('ch', 'c'), ('y', 'i'), ('e', 'i'), ('o', 'u')):
        s = s.replace(a, b)
    return re.sub(r'[aeiu\s]', '', s)


def match_villages(names: set[str]) -> dict[str, tuple[str | None, str]]:
    """{export spelling: (geo code or None, how it matched)}. Villages of the constituency (dbo.ac_village)
    are preferred over other villages of the tehsil."""
    places = query("""SELECT g.code, g.name_en AS name, CASE WHEN av.geo_code IS NULL THEN 0 ELSE 1 END AS inAc
                      FROM dbo.geo_node g LEFT JOIN dbo.ac_village av ON av.geo_code = g.code
                      WHERE g.level_code IN ('village', 'ulb') AND g.active = 1""")
    aliases = query("""SELECT a.geo_code AS code, a.alias FROM dbo.geo_alias a JOIN dbo.geo_node g ON g.code = a.geo_code
                       WHERE g.level_code IN ('village', 'ulb')""")
    in_ac = {p['code'] for p in places if p['inAc']}
    exact = {p['name'].upper(): p['code'] for p in places}
    # An alias spelled exactly like the export decides, even where spelling keys are ambiguous
    known: dict[str, set[str]] = {}
    for a in aliases:
        known.setdefault(a['alias'].strip().upper(), set()).add(a['code'])
    keys: dict[str, set[str]] = {}
    for code, name in [(p['code'], p['name']) for p in places] + [(a['code'], a['alias']) for a in aliases]:
        if re.search('[A-Za-z]', name or ''):
            keys.setdefault(_key(name), set()).add(code)

    def pick(codes: set[str]) -> str | None:
        ac = codes & in_ac
        chosen = ac or codes
        return next(iter(chosen)) if len(chosen) == 1 else None

    out: dict[str, tuple[str | None, str]] = {}
    for raw in names:
        name = raw.strip().upper()
        if name in NO_VILLAGE or name.startswith('(UNRESOLVED') or not re.search('[A-Z]', name):
            out[raw] = (None, 'no village in the export')
        elif name in exact:
            out[raw] = (exact[name], 'same name')
        elif (code := pick(known.get(name, set()))) is not None:
            out[raw] = (code, 'known spelling')
        elif (code := pick(keys.get(_key(name), set()))) is not None:
            out[raw] = (code, 'same name')
        else:
            close = difflib.get_close_matches(_key(name), list(keys), n=1, cutoff=0.85)
            code = pick(keys[close[0]]) if close else None
            out[raw] = (code, 'close spelling' if code else 'not matched')
    return out


def _count(value: str) -> int | None:
    value = (value or '').strip()
    return int(value) if value.isdigit() else None


# ------------------------------------------------------------------ the PDF

_PDF_COLUMNS = ['sr', 'Family_ID', 'Family_Head_Name', 'name_mr', 'Head_Mobile', 'Head_Address', 'address_mr',
                'Village', 'village_mr', 'Total_Members', 'Male', 'Female']
_CARD = re.compile(r'[A-Z]{2,4}\d{5,9}')


def read_pdf(path: Path) -> list[dict[str, str]]:
    """Every family row of the PDF report. Columns are found from each page's header; a word belongs to the row
    whose family ID is nearest it vertically (cells are centred, so a wrapped cell spreads above and below).
    The Marathi columns are not used: the PDF's font drops vowel signs (शिवाचा comes out as शवाचा)."""
    import pymupdf

    rows: list[dict[str, str]] = []
    with pymupdf.open(path) as doc:
        for page in doc:
            words = page.get_text('words')
            head = sorted((w for w in words if 14 < w[1] < 24), key=lambda w: w[0])
            if not head:
                continue
            pairs = list(zip(head, head[1:] + head[:1]))

            def at(word: str, after: str | None = None, nth: int = 0) -> float:
                return [w[0] for w, n in pairs if w[4] == word and (after is None or n[4] == after)][nth] - 3

            try:
                starts = [at('Sr'), at('Family', 'ID'), at('Family', 'Head', 0), at('Family', 'Head', 1),
                          at('Head', 'Mobile'), at('Head', 'Address', 0), at('Head', 'Address', 1),
                          at('Village', None, 0), at('Village', None, 1), at('Total'), at('Male'), at('Female')]
            except IndexError:
                raise ValueError(f'Page {page.number + 1}: not the "Voter Address Family" report layout') from None
            body = [w for w in words if w[1] > 24]
            column = [_PDF_COLUMNS[max(0, bisect.bisect_right(starts, w[0]) - 1)] for w in body]
            ids = sorted(((w[1] + w[3]) / 2, w[4]) for w, c in zip(body, column)
                         if c == 'Family_ID' and _CARD.fullmatch(w[4]))
            if not ids:
                continue
            ys = [y for y, _ in ids]
            cells: list[dict[str, list]] = [{} for _ in ids]
            for w, c in zip(body, column):
                y = (w[1] + w[3]) / 2
                k = bisect.bisect_left(ys, y)
                j = min((j for j in (k - 1, k) if 0 <= j < len(ys)), key=lambda j: abs(ys[j] - y))
                cells[j].setdefault(c, []).append((round(w[1]), w[0], w[4]))
            for cell in cells:
                rows.append({c: ' '.join(t for *_, t in sorted(cell.get(c, []))) for c in _PDF_COLUMNS})
    return rows


# ------------------------------------------------------------------ localities

_GAOTHAN = re.compile(r'\b(GAONTHAN|GAONATHAN|GAVATHAN|GAVTHAN|GAVATHA|GAOTHAN|GAONATHANATIL|GAVTHANATIL)\b')


def _is_village(words: list[str], keys: set[str], close: bool) -> bool:
    k = _key(' '.join(words))
    return bool(k) and (k in keys or close and any(difflib.SequenceMatcher(None, k, v).ratio() >= 0.85 for v in keys))


# "Tal." written before the taluka's name after the village ("... GHULEVADI TAL SANGAMANER")
_TAL = {'TAL', 'TA', 'TAL.', 'TA.'}


def taluka_keys() -> set[str]:
    """Spelling keys of the office's tehsil names and their aliases ("Sangamner tehsil" -> key of "Sangamner"),
    taken off the end of an address."""
    names = [r['name'] for r in query("""SELECT name_en AS name FROM dbo.geo_node WHERE level_code = 'tehsil'
                                         UNION SELECT a.alias FROM dbo.geo_alias a
                                         JOIN dbo.geo_node g ON g.code = a.geo_code WHERE g.level_code = 'tehsil'""")]
    cleaned = [re.sub(r'\b(tehsil|taluka|tahsil|part)\b|\(.*?\)', ' ', n or '', flags=re.IGNORECASE) for n in names]
    return {_key(n) for n in cleaned} - {''}


def locality(address: str | None, village_names: list[str], talukas: set[str] = frozenset()) -> str | None:
    """The part of the address inside the village: "PAZAR TALAV JAVAL AMBHORE" -> "Pazar Talav Javal". The last
    mention of the village (any spelling) near the end is taken off; one word after it stays as a sub-area
    ("KARKHANA MAIN GATE JAVAL GHULEVADI AMRUTNAGAR" -> "Karkhana Main Gate Javal, Amrutnagar").
    None: no address, or the address is only the village's name."""
    if not address or not address.strip():
        return None
    words = re.sub(r'\s+', ' ', address.upper()).strip(' ,.').split(' ')
    keys = {_key(n) for n in village_names if n} - {''}
    while len(words) > 1 and (words[-1] in _TAL or _key(words[-1]) in talukas):
        words = words[:-1]
    # An exact spelling of the village first, then a close one; the shortest words that match
    cut = next(((end - size, end) for close in (False, True) for end in (len(words), len(words) - 1)
                for size in (1, 2, 3) if end - size >= 0 and _is_village(words[end - size:end], keys, close)), None)
    if cut:
        rest = words[cut[1]:]
        words = words[:cut[0]]
        if rest:
            words = [*words, ',', *rest] if words else rest
    text = _GAOTHAN.sub('GAOTHAN', ' '.join(words)).replace(' ,', ',').strip(' ,')
    return text.title() if text else None


def _merge_spellings(names: Counter) -> dict[str, str]:
    """{spelling: the most common spelling of the same name} within one village ("Kumbhar Gali" ->
    "Kumbhar Galli")."""
    groups: dict[str, list[str]] = {}
    for name, _ in names.most_common():
        groups.setdefault(re.sub(r'(.)\1', r'\1', _key(name)) or name, []).append(name)
    return {n: same[0] for same in groups.values() for n in same}


# ------------------------------------------------------------------ loading

def read_rows(path: Path) -> list[dict[str, str]]:
    if path.suffix.lower() == '.pdf':
        return read_pdf(path)
    with path.open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    need = {'Family_ID', 'Family_Head_Name', 'Head_Mobile', 'Village', 'Total_Members', 'Male', 'Female'}
    if not rows or not need <= set(rows[0]):
        raise ValueError(f'Expected the columns {", ".join(sorted(need))}')
    return rows


def load(path: Path, user_code: str | None = None) -> dict:
    """Replace every family with the rows of this export (the PDF report or a CSV): the table holds one export
    of the voter software. Returns counts and the village matches."""
    rows = read_rows(path)
    if not rows:
        raise ValueError('No family rows found')
    matches = match_villages({r['Village'] for r in rows})
    spellings: dict[str, list[str]] = {}
    for p in query("SELECT code, name_en AS name FROM dbo.geo_node WHERE level_code IN ('village', 'ulb')"):
        spellings.setdefault(p['code'], []).append(p['name'])
    for a in query('SELECT geo_code AS code, alias FROM dbo.geo_alias'):
        spellings.setdefault(a['code'], []).append(a['alias'])

    talukas = taluka_keys()
    values, seen = [], Counter()
    for r in rows:
        sealed, digest, last4 = pii.mobile_columns(clean_mobile(r['Head_Mobile']))
        code = matches[r['Village']][0]
        address = re.sub(r'\s+', ' ', r.get('Head_Address') or '').strip() or None
        place = locality(address, [r['Village'], *spellings.get(code or '', [])], talukas)
        if place:
            seen[(code, place)] += 1
        values.append([r['Family_ID'].strip(), r['Family_Head_Name'].strip()[:150], sealed, digest, last4,
                       r['Village'].strip() or None, code, _count(r['Total_Members']), _count(r['Male']),
                       _count(r['Female']), (address or '')[:200] or None, place, path.name, user_code])
    by_village: dict[str | None, Counter] = {}
    for (code, place), n in seen.items():
        by_village.setdefault(code, Counter())[place] = n
    merged = {code: _merge_spellings(c) for code, c in by_village.items()}
    for v in values:
        if v[11]:
            v[11] = merged[v[6]][v[11]][:150]

    with transaction() as cur:
        cur.execute('DELETE FROM campaign.family')
        cur.fast_executemany = True
        cur.executemany("""INSERT INTO campaign.family (family_id, head_name, head_mobile, mobile_hash, mobile_last4,
                                   village_raw, geo_code, members, male, female, address, locality, source_file,
                                   loaded_by)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", values)
    per_village = Counter(r['Village'] for r in rows)
    return {'families': len(values), 'people': sum(v[7] or 0 for v in values),
            'withVillage': sum(1 for v in values if v[6]), 'withLocality': sum(1 for v in values if v[11]),
            'matches': sorted(((raw, code, how, per_village[raw]) for raw, (code, how) in matches.items()),
                              key=lambda m: -m[3])}
