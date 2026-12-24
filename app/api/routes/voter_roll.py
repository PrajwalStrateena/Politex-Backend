"""
Voter roll: the electoral roll of the constituency as saved by the Document reader (campaign.elector).
The PDFs come from voters.eci.gov.in (Download Electoral Roll), one per part, read and checked in the
Document reader before they are saved here.

GET /api/voter-roll/summary     electors, parts loaded, gender and age split, one row per part
GET /api/voter-roll/electors    page, pageSize, part, search (name, relative's name, EPIC, house number),
                                gender (M / F / T)
GET /api/voter-roll/map         the constituency outline and revenue circles; every village and the Municipal
                                Council with its outline or point, circle, polling station parts (Collector's
                                map) and its electors (through its parts, or parts linked by hand); the parts
                                with no village yet, with a guess
PUT /api/voter-roll/parts/{part}/village   link a part to a village ({geoCode}; null removes the link)

Campaign data: only roles with campaign.view, never joined with complaints, Work done, events or Super Data
(tracker task P02). Each page of electors returned is written to the audit log (REVEAL). The map shows counts
per village only, no names.
"""

import re
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.core.auth import CurrentUser, audit, require
from app.core.db import query, query_one, transaction
from app.core.errors import invalid, not_found

router = APIRouter(prefix='/voter-roll', tags=['voter roll'])

AGE_BANDS = [('18-25', 18, 25), ('26-35', 26, 35), ('36-45', 36, 45), ('46-60', 46, 60), ('61+', 61, 200)]


def _ac_no() -> int:
    return query_one('SELECT TOP 1 ac_number AS n FROM dbo.constituency')['n']


@router.get('/summary')
def summary(user: CurrentUser = Depends(require('campaign.view'))) -> dict:
    ac = _ac_no()
    totals = query_one(
        """SELECT COUNT(*) AS electors, COUNT(DISTINCT part_no) AS partCount,
                  SUM(CASE WHEN gender = 'M' THEN 1 ELSE 0 END) AS male,
                  SUM(CASE WHEN gender = 'F' THEN 1 ELSE 0 END) AS female,
                  SUM(CASE WHEN gender = 'T' THEN 1 ELSE 0 END) AS third,
                  SUM(CASE WHEN epic_no IS NULL THEN 1 ELSE 0 END) AS noEpic,
                  MAX(loaded_at) AS lastLoaded
           FROM campaign.elector WHERE ac_no = ?""", ac)
    bands = query(
        ' UNION ALL '.join(
            f"SELECT '{label}' AS band, {i} AS ord, COUNT(*) AS count FROM campaign.elector "
            f'WHERE ac_no = ? AND age BETWEEN {lo} AND {hi}'
            for i, (label, lo, hi) in enumerate(AGE_BANDS)) + ' ORDER BY ord', *([ac] * len(AGE_BANDS)))
    parts = query(
        """SELECT part_no AS part, COUNT(*) AS electors,
                  SUM(CASE WHEN gender = 'M' THEN 1 ELSE 0 END) AS male,
                  SUM(CASE WHEN gender = 'F' THEN 1 ELSE 0 END) AS female,
                  SUM(CASE WHEN gender = 'T' THEN 1 ELSE 0 END) AS third,
                  CAST(AVG(CAST(age AS DECIMAL(5, 1))) AS DECIMAL(5, 1)) AS avgAge,
                  COUNT(DISTINCT section_name) AS sections,
                  MIN(section_name) AS firstSection,
                  MAX(source_batch) AS batchId, MAX(loaded_at) AS loadedAt
           FROM campaign.elector WHERE ac_no = ?
           GROUP BY part_no ORDER BY part_no""", ac)
    return {'acNumber': ac, **totals,
            'ageBands': [{'band': b['band'], 'count': b['count']} for b in bands],
            'parts': parts}


@router.get('/electors')
def electors(request: Request, page: int = 0, pageSize: int = 50, part: int | None = None,
             search: str | None = None, gender: Literal['M', 'F', 'T'] | None = None,
             user: CurrentUser = Depends(require('campaign.view'))) -> dict:
    where, params = ['ac_no = ?'], [_ac_no()]
    if part is not None:
        where.append('part_no = ?')
        params.append(part)
    if gender:
        where.append('gender = ?')
        params.append(gender)
    if search and search.strip():
        needle = f'%{search.strip()}%'
        where.append('(full_name LIKE ? OR relative_name LIKE ? OR epic_no LIKE ? OR house_no LIKE ?)')
        params += [needle] * 4
    clause = ' AND '.join(where)
    page, pageSize = max(page, 0), min(max(pageSize, 1), 200)

    total = query_one(f'SELECT COUNT(*) AS n FROM campaign.elector WHERE {clause}', *params)['n']
    rows = query(
        f"""SELECT part_no AS part, serial_no AS serial, epic_no AS epic, full_name AS name, relation,
                   relative_name AS relativeName, house_no AS house, age, gender, section_name AS section
            FROM campaign.elector WHERE {clause}
            ORDER BY part_no, serial_no OFFSET ? ROWS FETCH NEXT ? ROWS ONLY""",
        *params, page * pageSize, pageSize)
    if rows:
        note = '; '.join(f'{k}={v}' for k, v in
                         (('part', part), ('search', search), ('gender', gender), ('page', page)) if v not in (None, ''))
        audit('REVEAL', 'campaign.elector', f'AC{params[0]}', user.code, request,
              f'{len(rows)} electors listed' + (f' ({note})' if note else ''))
    return {'items': rows, 'page': page, 'pageSize': pageSize, 'total': total}


# ------------------------------------------------------------------ voter map

_COUNTS = """COUNT(*) AS electors,
             SUM(CASE WHEN e.gender = 'M' THEN 1 ELSE 0 END) AS male,
             SUM(CASE WHEN e.gender = 'F' THEN 1 ELSE 0 END) AS female,
             SUM(CASE WHEN e.gender = 'T' THEN 1 ELSE 0 END) AS third"""


def _places(ac: int) -> list[dict]:
    """Villages and the Municipal Council, with the revenue circle and polling station parts of those in the
    constituency (dbo.ac_village, from the Collector's map)."""
    return query("""SELECT g.code, g.name_en AS name, g.name_mr AS nameMr, g.level_code AS level,
                           p.name_en AS tehsil, CAST(g.latitude AS FLOAT) AS lat, CAST(g.longitude AS FLOAT) AS lon,
                           g.boundary_geojson AS boundary, av.circle_code AS circle,
                           av.part_from AS partFrom, av.part_to AS partTo
                    FROM dbo.geo_node g LEFT JOIN dbo.geo_node p ON p.code = g.parent_code
                    LEFT JOIN dbo.ac_village av ON av.geo_code = g.code AND av.ac_no = ?
                    WHERE g.active = 1 AND g.level_code IN ('village', 'ulb') ORDER BY g.name_en""", ac)


# "ता. संगमनेर", "जि. अहमदनगर", "Tal. Sangamner": the taluka and district printed after the village, not the place
_TALUKA_DISTRICT = re.compile(r'(ता|तालुका|जि|जिल्हा|tal|taluka|dist|district)\.?\s*[-:]?\s*\S+', re.IGNORECASE)


def _guess(sections: list[str], names: list[tuple[str, str]]) -> str | None:
    """The place whose name (English, Marathi or an alias) appears in most of the part's section names; the
    longest name wins a tie, so "Sangamner Khurd" beats "Sangamner"."""
    text = [_TALUKA_DISTRICT.sub(' ', s).casefold() for s in sections if s]
    best, best_key = None, (0, 0)
    for code, name in names:
        hits = sum(name in t for t in text)
        if hits and (hits, len(name)) > best_key:
            best, best_key = code, (hits, len(name))
    return best


@router.get('/map')
def voter_map(user: CurrentUser = Depends(require('campaign.view'))) -> dict:
    ac = _ac_no()
    places = _places(ac)
    by_part = {r['part']: r for r in query(
        f"""SELECT e.part_no AS part, {_COUNTS} FROM campaign.elector e WHERE e.ac_no = ? GROUP BY e.part_no""", ac)}
    # A part belongs to the village a person linked it to, else to the village(s) whose polling station range on
    # the Collector's map holds it (parts 23-29 are shared by four villages)
    override = {r['part']: r['code'] for r in query(
        'SELECT part_no AS part, geo_code AS code FROM campaign.part_village WHERE ac_no = ?', ac)}
    ranges = [(p['code'], p['partFrom'], p['partTo']) for p in places if p['partFrom'] is not None]
    owners = {part: [override[part]] if part in override else [c for c, lo, hi in ranges if lo <= part <= hi]
              for part in by_part}

    totals: dict[str, dict] = {}
    for part, codes in owners.items():
        for code in codes:
            t = totals.setdefault(code, {'electors': 0, 'male': 0, 'female': 0, 'third': 0, 'partNumbers': []})
            for k in ('electors', 'male', 'female', 'third'):
                t[k] += by_part[part][k]
            t['partNumbers'].append(part)

    unlinked = [dict(by_part[part]) for part, codes in sorted(owners.items()) if not codes]
    if unlinked:
        sections: dict[int, list[str]] = {}
        for r in query("""SELECT DISTINCT part_no AS part, section_name AS section FROM campaign.elector
                          WHERE ac_no = ? AND section_name IS NOT NULL""", ac):
            sections.setdefault(r['part'], []).append(r['section'])
        names = [(p['code'], n.casefold()) for p in places for n in (p['name'], p['nameMr']) if n and len(n) >= 3]
        names += [(a['code'], a['alias'].casefold()) for a in query(
            """SELECT a.geo_code AS code, a.alias FROM dbo.geo_alias a JOIN dbo.geo_node g ON g.code = a.geo_code
               WHERE g.level_code IN ('village', 'ulb') AND LEN(a.alias) >= 3""")]
        for u in unlinked:
            u['sections'] = sorted(sections.get(u['part'], []))[:5]
            u['guess'] = _guess(sections.get(u['part'], []), names)

    sharing: dict[tuple, list[str]] = {}
    for p in places:
        if p['partFrom'] is not None:
            sharing.setdefault((p['partFrom'], p['partTo']), []).append(p['name'])
    area = query_one("SELECT TOP 1 g.code, g.name_en AS name, g.boundary_geojson AS boundary FROM dbo.geo_node g "
                     "WHERE g.level_code = 'constituency'")
    items = []
    for p in places:
        t = totals.get(p['code'], {'electors': 0, 'male': 0, 'female': 0, 'third': 0, 'partNumbers': []})
        shared = [n for n in sharing.get((p['partFrom'], p['partTo']), []) if n != p['name']]
        items.append({**p, **t, 'parts': len(t['partNumbers']), 'sharedWith': shared,
                      # In the constituency: on the Collector's list of its villages
                      'inside': p['circle'] is not None})
    circles = query('SELECT code, name_en AS name, name_mr AS nameMr, colour, boundary_geojson AS boundary '
                    'FROM dbo.revenue_circle '
                    'ORDER BY sort_order')
    return {'acNumber': ac, 'constituency': area, 'circles': circles, 'items': items, 'unlinked': unlinked,
            'electors': sum(r['electors'] for r in by_part.values())}


class PartVillageIn(BaseModel):
    geoCode: str | None = Field(default=None, max_length=40)


@router.put('/parts/{part}/village')
def link_part(part: int, body: PartVillageIn, request: Request,
              user: CurrentUser = Depends(require('campaign.view'))) -> dict:
    ac = _ac_no()
    if not query_one('SELECT TOP 1 1 AS ok FROM campaign.elector WHERE ac_no = ? AND part_no = ?', ac, part):
        raise not_found(f'Part {part} is not in the voter roll')
    if body.geoCode and not query_one("SELECT 1 AS ok FROM dbo.geo_node WHERE code = ? AND active = 1 "
                                      "AND level_code IN ('village', 'ulb')", body.geoCode):
        raise invalid('Choose a village', [{'field': 'geoCode', 'message': 'Unknown village'}])
    with transaction() as cur:
        cur.execute('DELETE FROM campaign.part_village WHERE ac_no = ? AND part_no = ?', ac, part)
        if body.geoCode:
            cur.execute('INSERT INTO campaign.part_village (ac_no, part_no, geo_code, set_by) VALUES (?, ?, ?, ?)',
                        ac, part, body.geoCode, user.code)
        audit('UPDATE', 'campaign.part_village', f'AC{ac}-{part}', user.code, request,
              f'village={body.geoCode or "none"}', cur=cur)
    return {'part': part, 'geoCode': body.geoCode}
