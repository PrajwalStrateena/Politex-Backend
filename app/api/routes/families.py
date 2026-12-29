"""
Families: the family list exported by the office's voter software (campaign.family), loaded with
`python -m app.cli import-families`.

What a "family" of the export is, by its member count (KINDS):
  household  2–10 people: a real family, the unit for door-to-door work
  single     1 person: usually a voter the software did not link to a family
  large      11–50: a joint family or one building; check before counting it as one house
  block      51 or more: the software put a whole address or locality under one head; not a household

GET /api/families/summary     totals, kinds, family sizes, revenue circles, villages (with polling stations,
                              kinds and localities) and the export's village spellings that match no village
GET /api/families/localities  village (geo code, or NONE): the localities of that village (from the head's
                              address: vasti, wadi, mala, gaothan, landmark) with their kinds
GET /api/families             page, pageSize, search (head of family, family ID or address; a mobile or its last
                              4 digits for roles with pii.reveal), village (geo code, or NONE for no village),
                              circle, locality (name, or NONE), kind (household / single / large / block),
                              size (1, 2, 3-4, 5-6, 7-10, 11+, unknown), mobile (yes / no),
                              sort (members / name / village / locality / id)
GET /api/families/{id}        one family, with the families that share its head's mobile (likely one household)
                              and the families in its village whose head has the same surname (possibly related)

Campaign data: only roles with campaign.view, never joined with complaints, Work done, events or Super Data
(tracker task P02). Mobiles are masked (******1234) unless the role has pii.reveal; each page of names, and each
page with full numbers, is written to the audit log (REVEAL).
"""

from typing import Literal

from fastapi import APIRouter, Depends, Request

from app.api.routes.complaints import pii_mobile
from app.core.auth import CurrentUser, audit, require
from app.core.db import query, query_one
from app.core.errors import not_found
from app.services import pii

router = APIRouter(prefix='/families', tags=['families'])

# Family-size groups: label, lowest, highest
SIZES = [('1', 1, 1), ('2', 2, 2), ('3-4', 3, 4), ('5-6', 5, 6), ('7-10', 7, 10), ('11+', 11, 10_000)]
_SIZE_CASE = 'CASE ' + ' '.join(f"WHEN f.members BETWEEN {lo} AND {hi} THEN '{label}'" for label, lo, hi in SIZES) + \
    " ELSE 'unknown' END"
# What the export's "family" is: kind, lowest, highest members (see the module notes)
KINDS = [('household', 2, 10), ('single', 1, 1), ('large', 11, 50), ('block', 51, 10_000_000)]
Kind = Literal['household', 'single', 'large', 'block']
_KIND_CASE = 'CASE ' + ' '.join(f"WHEN f.members BETWEEN {lo} AND {hi} THEN '{k}'" for k, lo, hi in KINDS) + \
    " ELSE 'unknown' END"

# The office's assembly constituency (dbo.constituency): its villages, circles and polling stations
_AC = '(SELECT TOP 1 ac_number FROM dbo.constituency WHERE active = 1 ORDER BY ac_number)'

_FROM = f"""FROM campaign.family f
           LEFT JOIN dbo.geo_node g ON g.code = f.geo_code
           LEFT JOIN dbo.ac_village av ON av.geo_code = f.geo_code AND av.ac_no = {_AC}"""

_COUNTS = """COUNT(*) AS families, ISNULL(SUM(f.members), 0) AS people, ISNULL(SUM(f.male), 0) AS male,
             ISNULL(SUM(f.female), 0) AS female,
             SUM(CASE WHEN f.mobile_last4 IS NOT NULL THEN 1 ELSE 0 END) AS withMobile,
             SUM(CASE WHEN f.members IS NULL THEN 1 ELSE 0 END) AS uncounted,
             SUM(CASE WHEN f.members = 1 THEN 1 ELSE 0 END) AS single,
             SUM(CASE WHEN f.members >= 7 THEN 1 ELSE 0 END) AS large,
             SUM(CASE WHEN f.members BETWEEN 2 AND 10 THEN 1 ELSE 0 END) AS households,
             ISNULL(SUM(CASE WHEN f.members BETWEEN 2 AND 10 THEN f.members END), 0) AS householdPeople,
             SUM(CASE WHEN f.members BETWEEN 2 AND 10 AND f.mobile_last4 IS NOT NULL THEN 1 ELSE 0 END)
               AS householdsWithMobile,
             SUM(CASE WHEN f.members > 50 THEN 1 ELSE 0 END) AS blocks,
             ISNULL(SUM(CASE WHEN f.members > 50 THEN f.members END), 0) AS blockPeople,
             COUNT(DISTINCT f.locality) AS localities"""


_COLUMNS = """f.family_id AS id, f.head_name AS head, f.head_mobile AS mobile, f.mobile_last4 AS last4,
              f.village_raw AS villageRaw, f.geo_code AS geoCode, g.name_en AS village, g.name_mr AS villageMr,
              av.circle_code AS circle, av.part_from AS partFrom, av.part_to AS partTo,
              f.address, f.locality, f.members, f.male, f.female"""


def _mobiles(rows: list[dict], reveal: bool) -> int:
    """Full mobiles for roles with pii.reveal, else ******1234. Returns how many full numbers were shown."""
    revealed = 0
    for r in rows:
        sealed, last4 = r.pop('mobile'), r.pop('last4')
        if reveal and sealed:
            r['mobile'] = pii.decrypt(sealed)
            revealed += 1
        else:
            r['mobile'] = f'******{last4}' if last4 else None
    return revealed


def _with_kind(rows: list[dict]) -> list[dict]:
    for r in rows:
        m = r.get('members')
        r['kind'] = next((k for k, lo, hi in KINDS if m is not None and lo <= m <= hi), 'unknown')
    return rows


@router.get('/summary')
def summary(user: CurrentUser = Depends(require('campaign.view'))) -> dict:
    totals = query_one(f'SELECT {_COUNTS}, COUNT(DISTINCT f.geo_code) AS villageCount, '
                       f'COUNT(DISTINCT CONCAT(f.geo_code, NCHAR(1), f.locality)) AS localityCount, '
                       f'SUM(CASE WHEN f.geo_code IS NULL THEN 1 ELSE 0 END) AS noVillage, '
                       f'ISNULL(SUM(CASE WHEN f.geo_code IS NULL THEN f.members END), 0) AS noVillagePeople, '
                       f'SUM(CASE WHEN f.locality IS NOT NULL THEN 1 ELSE 0 END) AS withLocality, '
                       f'MAX(f.loaded_at) AS loadedAt, MAX(f.source_file) AS sourceFile {_FROM}')
    sizes = {r['size']: r for r in query(f"""SELECT {_SIZE_CASE} AS size, COUNT(*) AS families,
                                                    ISNULL(SUM(f.members), 0) AS people
                                             {_FROM} GROUP BY {_SIZE_CASE}""")}
    kinds = {r['kind']: r for r in query(f"""SELECT {_KIND_CASE} AS kind, COUNT(*) AS families,
                                                    ISNULL(SUM(f.members), 0) AS people,
                                                    SUM(CASE WHEN f.mobile_last4 IS NOT NULL THEN 1 ELSE 0 END)
                                                      AS withMobile
                                             {_FROM} GROUP BY {_KIND_CASE}""")}
    circles = query(f"""SELECT c.code, c.name_en AS name, c.name_mr AS nameMr, c.colour, {_COUNTS},
                               COUNT(DISTINCT f.geo_code) AS villages
                        FROM dbo.revenue_circle c
                        LEFT JOIN dbo.ac_village av ON av.circle_code = c.code AND av.ac_no = {_AC}
                        LEFT JOIN campaign.family f ON f.geo_code = av.geo_code
                        GROUP BY c.code, c.name_en, c.name_mr, c.colour, c.sort_order ORDER BY c.sort_order""")
    villages = query(f"""SELECT f.geo_code AS code, g.name_en AS name, g.name_mr AS nameMr, av.circle_code AS circle,
                                av.part_from AS partFrom, av.part_to AS partTo, {_COUNTS},
                                COUNT(DISTINCT f.village_raw) AS spellings
                         {_FROM} WHERE f.geo_code IS NOT NULL
                         GROUP BY f.geo_code, g.name_en, g.name_mr, av.circle_code, av.part_from, av.part_to
                         ORDER BY families DESC""")
    unmatched = query("""SELECT ISNULL(NULLIF(LTRIM(f.village_raw), ''), '(blank)') AS village, COUNT(*) AS families,
                                ISNULL(SUM(f.members), 0) AS people
                         FROM campaign.family f WHERE f.geo_code IS NULL
                         GROUP BY ISNULL(NULLIF(LTRIM(f.village_raw), ''), '(blank)') ORDER BY families DESC""")
    empty = {'families': 0, 'people': 0, 'withMobile': 0}
    return {**totals,
            'kinds': [{'kind': k, **{x: kinds.get(k, empty)[x] for x in empty}} for k in [*(k[0] for k in KINDS),
                                                                                           'unknown']],
            'sizes': [{'size': label, **{k: sizes.get(label, {}).get(k, 0) for k in ('families', 'people')}}
                      for label in [s[0] for s in SIZES] + ['unknown']],
            'circles': circles, 'villages': villages, 'unmatched': unmatched}


@router.get('/localities')
def localities(village: str, user: CurrentUser = Depends(require('campaign.view'))) -> list[dict]:
    """The localities of one village, largest first; families whose address names no locality come as null."""
    where, params = ('f.geo_code IS NULL', ()) if village == 'NONE' else ('f.geo_code = ?', (village,))
    return query(f"""SELECT f.locality AS name, {_COUNTS}
                     FROM campaign.family f WHERE {where}
                     GROUP BY f.locality ORDER BY CASE WHEN f.locality IS NULL THEN 1 ELSE 0 END, households DESC,
                              people DESC""", *params)


@router.get('')
def families(request: Request, page: int = 0, pageSize: int = 50, search: str | None = None,
             village: str | None = None, circle: str | None = None, locality: str | None = None,
             kind: Kind | None = None, size: str | None = None, mobile: Literal['yes', 'no'] | None = None,
             sort: Literal['members', 'name', 'village', 'locality', 'id'] = 'members',
             user: CurrentUser = Depends(require('campaign.view'))) -> dict:
    where, params = ['1 = 1'], []
    if village == 'NONE':
        where.append('f.geo_code IS NULL')
    elif village:
        where.append('f.geo_code = ?')
        params.append(village)
    if circle:
        where.append('av.circle_code = ?')
        params.append(circle)
    if locality == 'NONE':
        where.append('f.locality IS NULL')
    elif locality:
        where.append('f.locality = ?')
        params.append(locality)
    if kind:
        lo, hi = next((lo, hi) for k, lo, hi in KINDS if k == kind)
        where.append('f.members BETWEEN ? AND ?')
        params += [lo, hi]
    if size == 'unknown':
        where.append('f.members IS NULL')
    elif size:
        band = next((s for s in SIZES if s[0] == size), None)
        if band:
            where.append('f.members BETWEEN ? AND ?')
            params += [band[1], band[2]]
    if mobile:
        where.append(f"f.mobile_last4 IS {'NOT ' if mobile == 'yes' else ''}NULL")
    reveal = user.can('pii.reveal')
    if search and search.strip():
        text = search.strip()
        digits = ''.join(ch for ch in text if ch.isdigit())
        full = pii_mobile(text)
        if reveal and full:
            where.append('f.mobile_hash = ?')
            params.append(pii.mobile_hash(full))
        elif reveal and len(digits) == 4 and digits == text:
            where.append('f.mobile_last4 = ?')
            params.append(digits)
        else:
            where.append('(f.head_name LIKE ? OR f.family_id LIKE ? OR f.address LIKE ?)')
            params += [f'%{text}%'] * 3
    clause = ' AND '.join(where)
    page, pageSize = max(page, 0), min(max(pageSize, 1), 200)
    order = {'members': 'f.members DESC, f.family_id', 'name': 'f.head_name, f.family_id',
             'village': 'g.name_en, f.locality, f.head_name', 'locality': 'f.locality, f.head_name',
             'id': 'f.family_id'}[sort]

    total = query_one(f'SELECT COUNT(*) AS n {_FROM} WHERE {clause}', *params)['n']
    rows = query(f"""SELECT {_COLUMNS} {_FROM} WHERE {clause}
                     ORDER BY {order} OFFSET ? ROWS FETCH NEXT ? ROWS ONLY""", *params, page * pageSize, pageSize)
    revealed = _mobiles(rows, reveal)
    if rows:
        note = '; '.join(f'{k}={v}' for k, v in (('search', search), ('village', village), ('circle', circle),
                                                ('locality', locality), ('kind', kind), ('size', size),
                                                ('mobile', mobile), ('page', page)) if v not in (None, ''))
        audit('REVEAL', 'campaign.family', 'list', user.code, request,
              f'{len(rows)} families listed' + (f', {revealed} full mobiles' if revealed else '') +
              (f' ({note})' if note else ''))
    return {'items': _with_kind(rows), 'page': page, 'pageSize': pageSize, 'total': total}


@router.get('/{family_id}')
def family(family_id: str, request: Request, user: CurrentUser = Depends(require('campaign.view'))) -> dict:
    row = query_one(f'SELECT {_COLUMNS}, f.mobile_hash AS hash, f.source_file AS sourceFile {_FROM} '
                    'WHERE f.family_id = ?', family_id)
    if row is None:
        raise not_found(f'Family {family_id} not found')
    digest = row.pop('hash')
    # Heads are written surname first ("Gavare Manaji Haraku")
    surname = row['head'].split()[0] if row['head'].split() else ''
    same_mobile = query(f"""SELECT TOP 50 {_COLUMNS} {_FROM}
                            WHERE f.mobile_hash = ? AND f.family_id <> ? ORDER BY f.members DESC""",
                        digest, family_id) if digest else []
    same_surname, surname_total = [], 0
    if len(surname) >= 3 and row['geoCode']:
        where = "f.geo_code = ? AND f.family_id <> ? AND (f.head_name = ? OR f.head_name LIKE ?)"
        args = (row['geoCode'], family_id, surname, surname + ' %')
        surname_total = query_one(f'SELECT COUNT(*) AS n FROM campaign.family f WHERE {where}', *args)['n']
        same_surname = query(f"""SELECT TOP 50 {_COLUMNS} {_FROM} WHERE {where}
                                 ORDER BY f.members DESC, f.head_name""", *args)
    reveal = user.can('pii.reveal')
    revealed = _mobiles([row], reveal) + _mobiles(same_mobile, reveal) + _mobiles(same_surname, reveal)
    audit('REVEAL', 'campaign.family', family_id[:64], user.code, request,
          f'family opened with {len(same_mobile) + len(same_surname)} related families'
          + (f', {revealed} full mobiles' if revealed else ''))
    return {**_with_kind([row])[0], 'surname': surname, 'sameMobile': _with_kind(same_mobile),
            'sameSurname': _with_kind(same_surname), 'sameSurnameTotal': surname_total}
