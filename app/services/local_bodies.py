"""
Local bodies: the constituency's voters by Zilla Parishad gat, Panchayat Samiti gan and Nagar Parishad prabhag.

The roll is published by part (polling station). A part belongs to a village (dbo.ac_village ranges from the
Collector's map, or campaign.part_village set by hand); a village votes in one PS gan (campaign.village_gan);
a gan is inside one ZP gat (dbo.geo_node parent); a gat inside its tehsil, whose Panchayat Samiti it elects.
The town's parts belong to the Municipal Council and, once entered, to a prabhag (campaign.part_prabhag).

A part shared by villages in two gans (parts 23-29 are shared by four villages) counts in both and is listed
as shared, so the office knows those totals overlap.

The State Election Commission publishes the gats, gans and prabhags before each local election; the office
enters them on the Voter roll page or loads them as a CSV (local_bodies.csv, also read from a data pack):

  level      ZP gat | PS gan | Prabhag (also zp_group, ps_gan, prabhag)
  name_en    e.g. "Talegaon gat", "Prabhag 4"
  name_mr    optional
  parent     a gat's tehsil, a gan's gat, a prabhag's Municipal Council: code, English or Marathi name
  villages   a gan's villages, separated by ; (code, English or Marathi name, or a spelling in geo_alias)
  parts      a prabhag's parts, e.g. "131-135; 140"
"""

import csv
import io
import re
from collections.abc import Iterable

from app.core.db import query

LEVELS = {'zp_group': 'ZP gat', 'ps_gan': 'PS gan', 'prabhag': 'Prabhag'}
PARENT_LEVEL = {'zp_group': ('tehsil',), 'ps_gan': ('zp_group',), 'prabhag': ('ulb',)}
# Whole areas for the voter list: villages (ZP and PS elections) and towns (Nagar Parishad elections)
AREAS = {'RURAL': 'village', 'URBAN': 'ulb'}
PREFIX = {'zp_group': 'ZP', 'ps_gan': 'GAN', 'prabhag': 'PRB'}
_LEVEL_WORDS = {'zp_group': 'zp_group', 'zp gat': 'zp_group', 'gat': 'zp_group', 'zilla parishad gat': 'zp_group',
                'ps_gan': 'ps_gan', 'ps gan': 'ps_gan', 'gan': 'ps_gan', 'panchayat samiti gan': 'ps_gan',
                'prabhag': 'prabhag', 'ward': 'prabhag', 'nagar parishad prabhag': 'prabhag'}


class LocalBodyError(ValueError):
    pass


# ------------------------------------------------------------------ parts of each place

def places(ac: int) -> list[dict]:
    """Villages and the Municipal Council, with their tehsil and polling station range (Collector's map)."""
    return query("""SELECT g.code, g.name_en AS name, g.name_mr AS nameMr, g.level_code AS level,
                           g.parent_code AS parent, p.name_en AS tehsil, CAST(g.latitude AS FLOAT) AS lat,
                           CAST(g.longitude AS FLOAT) AS lon, g.boundary_geojson AS boundary,
                           av.circle_code AS circle, av.part_from AS partFrom, av.part_to AS partTo
                    FROM dbo.geo_node g LEFT JOIN dbo.geo_node p ON p.code = g.parent_code
                    LEFT JOIN dbo.ac_village av ON av.geo_code = g.code AND av.ac_no = ?
                    WHERE g.active = 1 AND g.level_code IN ('village', 'ulb') ORDER BY g.name_en""", ac)


def part_owners(ac: int, parts: Iterable[int], where: list[dict]) -> dict[int, list[str]]:
    """The village(s) each part belongs to: the one a person linked it to, else those whose polling station range
    holds it."""
    override = {r['part']: r['code'] for r in query(
        'SELECT part_no AS part, geo_code AS code FROM campaign.part_village WHERE ac_no = ?', ac)}
    ranges = [(p['code'], p['partFrom'], p['partTo']) for p in where if p['partFrom'] is not None]
    return {part: [override[part]] if part in override else [c for c, lo, hi in ranges if lo <= part <= hi]
            for part in parts}


def _part_counts(ac: int) -> dict[int, dict]:
    return {r['part']: r for r in query(
        """SELECT part_no AS part, COUNT(*) AS electors,
                  SUM(CASE WHEN gender = 'M' THEN 1 ELSE 0 END) AS male,
                  SUM(CASE WHEN gender = 'F' THEN 1 ELSE 0 END) AS female
           FROM campaign.elector WHERE ac_no = ? GROUP BY part_no""", ac)}


def _total(parts: set[int], counts: dict[int, dict]) -> dict:
    """Electors of a set of parts, each part once."""
    rows = [counts[p] for p in parts if p in counts]
    return {'electors': sum(r['electors'] for r in rows), 'male': sum(r['male'] for r in rows),
            'female': sum(r['female'] for r in rows), 'partNumbers': sorted(parts)}


def _nodes(level: str) -> list[dict]:
    return query("""SELECT code, name_en AS name, name_mr AS nameMr, parent_code AS parent FROM dbo.geo_node
                    WHERE level_code = ? AND active = 1""", level)


def _natural(name: str) -> tuple:
    """"Prabhag 10" after "Prabhag 9"."""
    return tuple((0, int(t), '') if t.isdigit() else (1, 0, t.casefold()) for t in re.split(r'(\d+)', name or '') if t)


def tree(ac: int) -> dict:
    """Panchayat Samitis (tehsils) → ZP gats → PS gans → villages, and Nagar Parishads → prabhags, with electors."""
    counts = _part_counts(ac)
    where = places(ac)
    owners = part_owners(ac, counts, where)
    village_parts: dict[str, set[int]] = {}
    for part, codes in owners.items():
        for code in codes:
            village_parts.setdefault(code, set()).add(part)
    shared = {part for part, codes in owners.items() if len(codes) > 1}

    gan_of = {r['village']: r['gan'] for r in query(
        'SELECT geo_code AS village, gan_code AS gan FROM campaign.village_gan')}
    gats, gans = _nodes('zp_group'), _nodes('ps_gan')
    tehsils = query("""SELECT code, name_en AS name, name_mr AS nameMr FROM dbo.geo_node
                       WHERE level_code = 'tehsil' AND active = 1 ORDER BY name_en""")

    def village_row(p: dict) -> dict:
        parts = village_parts.get(p['code'], set())
        return {'code': p['code'], 'name': p['name'], 'nameMr': p['nameMr'], **_total(parts, counts),
                'sharedParts': sorted(parts & shared)}

    inside = [p for p in where if p['circle'] is not None or p['code'] in village_parts]
    villages = [p for p in inside if p['level'] == 'village']
    samitis = []
    for t in tehsils:
        mine = [v for v in villages if v['parent'] == t['code']]
        gat_rows = []
        for gat in sorted((g for g in gats if g['parent'] == t['code']), key=lambda g: _natural(g['name'])):
            gan_rows = []
            for gan in sorted((g for g in gans if g['parent'] == gat['code']), key=lambda g: _natural(g['name'])):
                rows = [village_row(v) for v in villages if gan_of.get(v['code']) == gan['code']]
                parts = set().union(*(set(r['partNumbers']) for r in rows))
                gan_rows.append({**gan, **_total(parts, counts), 'villages': rows})
            parts = set().union(*(set(g['partNumbers']) for g in gan_rows))
            gat_rows.append({**gat, **_total(parts, counts), 'gans': gan_rows})
        parts = set().union(*(village_parts.get(v['code'], set()) for v in mine))
        unassigned = [village_row(v) for v in mine if v['code'] not in gan_of]
        if not (mine or gat_rows):
            continue
        samitis.append({**t, **_total(parts, counts), 'villageCount': len(mine), 'gats': gat_rows,
                        'unassigned': sorted(unassigned, key=lambda r: -r['electors'])})

    part_prabhag = {r['part']: r['code'] for r in query(
        'SELECT part_no AS part, prabhag_code AS code FROM campaign.part_prabhag WHERE ac_no = ?', ac)}
    prabhags = _nodes('prabhag')
    councils = []
    for u in (p for p in inside if p['level'] == 'ulb'):
        parts = village_parts.get(u['code'], set())
        rows = []
        for pr in sorted((x for x in prabhags if x['parent'] == u['code']), key=lambda x: _natural(x['name'])):
            mine = {p for p, c in part_prabhag.items() if c == pr['code']}
            rows.append({**pr, **_total(mine, counts)})
        councils.append({'code': u['code'], 'name': u['name'], 'nameMr': u['nameMr'], **_total(parts, counts),
                         'partFrom': u['partFrom'], 'partTo': u['partTo'], 'prabhags': rows,
                         'unassignedParts': [{'part': p, 'electors': counts[p]['electors']}
                                             for p in sorted(parts) if p not in part_prabhag and p in counts]})

    unlinked = sorted(p for p, codes in owners.items() if not codes)
    kind = {p['code']: p['level'] for p in where}
    area = {name: _total({p for p, codes in owners.items() if any(kind.get(c) == level for c in codes)}, counts)
            for name, level in (('rural', 'village'), ('urban', 'ulb'))}
    return {'acNumber': ac, 'electors': sum(r['electors'] for r in counts.values()), **area,
            'panchayatSamitis': samitis, 'nagarParishads': councils,
            'unlinkedParts': [{'part': p, 'electors': counts[p]['electors']} for p in unlinked]}


def parts_of(ac: int, code: str) -> set[int] | None:
    """The parts of the roll inside a tehsil, gat, gan, village, Municipal Council or prabhag, or RURAL (villages:
    Zilla Parishad and Panchayat Samiti) or URBAN (Municipal Councils: Nagar Parishad); None if the code is no
    such place."""
    if code in AREAS:
        where = places(ac)
        kind = {p['code']: p['level'] for p in where}
        parts = [r['part'] for r in query('SELECT DISTINCT part_no AS part FROM campaign.elector WHERE ac_no = ?', ac)]
        return {p for p, codes in part_owners(ac, parts, where).items()
                if any(kind.get(c) == AREAS[code] for c in codes)}
    node = query("SELECT code, level_code AS level FROM dbo.geo_node WHERE code = ?", code)
    if not node:
        return None
    level = node[0]['level']
    if level == 'prabhag':
        return {r['part'] for r in query('SELECT part_no AS part FROM campaign.part_prabhag '
                                         'WHERE ac_no = ? AND prabhag_code = ?', ac, code)}
    parts = [r['part'] for r in query('SELECT DISTINCT part_no AS part FROM campaign.elector WHERE ac_no = ?', ac)]
    owners = part_owners(ac, parts, places(ac))
    if level in ('village', 'ulb'):
        villages = {code}
    elif level == 'ps_gan':
        villages = {r['v'] for r in query('SELECT geo_code AS v FROM campaign.village_gan WHERE gan_code = ?', code)}
    elif level == 'zp_group':
        villages = {r['v'] for r in query("""SELECT vg.geo_code AS v FROM campaign.village_gan vg
                                             JOIN dbo.geo_node g ON g.code = vg.gan_code WHERE g.parent_code = ?""",
                                          code)}
    elif level == 'tehsil':
        villages = {r['v'] for r in query("SELECT code AS v FROM dbo.geo_node WHERE parent_code = ? "
                                          "AND level_code = 'village'", code)}
    else:
        return None
    return {p for p, codes in owners.items() if villages & set(codes)}


# ------------------------------------------------------------------ adding places

def _slug(name: str) -> str:
    return re.sub(r'[^A-Z0-9]+', '-', name.upper()).strip('-')[:28] or 'X'


def new_code(cur, level: str, name: str) -> str:
    base = f'{PREFIX[level]}-{_slug(name)}'
    code, n = base, 2
    while cur.execute('SELECT 1 FROM dbo.geo_node WHERE code = ?', code).fetchone():
        code, n = f'{base}-{n}', n + 1
    return code


def create(cur, level: str, name: str, name_mr: str | None, parent: str) -> str:
    """Adds a gat, gan or prabhag; returns its code."""
    if level not in LEVELS:
        raise LocalBodyError(f'Level must be one of {", ".join(LEVELS)}')
    row = cur.execute('SELECT level_code FROM dbo.geo_node WHERE code = ? AND active = 1', parent).fetchone()
    if row is None or row[0] not in PARENT_LEVEL[level]:
        raise LocalBodyError(f'A {LEVELS[level]} goes inside a {" or ".join(PARENT_LEVEL[level])}')
    if cur.execute('SELECT 1 FROM dbo.geo_node WHERE level_code = ? AND parent_code = ? AND name_en = ? '
                   'AND active = 1', level, parent, name).fetchone():
        raise LocalBodyError(f'There is already a {LEVELS[level]} called {name} there')
    code = new_code(cur, level, name)
    cur.execute('INSERT INTO dbo.geo_node (code, level_code, parent_code, name_en, name_mr) VALUES (?, ?, ?, ?, ?)',
                code, level, parent, name, name_mr or None)
    return code


def set_gan(cur, village: str, gan: str | None, user: str | None) -> None:
    cur.execute('DELETE FROM campaign.village_gan WHERE geo_code = ?', village)
    if gan:
        cur.execute('INSERT INTO campaign.village_gan (geo_code, gan_code, set_by) VALUES (?, ?, ?)',
                    village, gan, user)


def set_prabhag(cur, ac: int, part: int, prabhag: str | None, user: str | None) -> None:
    cur.execute('DELETE FROM campaign.part_prabhag WHERE ac_no = ? AND part_no = ?', ac, part)
    if prabhag:
        cur.execute('INSERT INTO campaign.part_prabhag (ac_no, part_no, prabhag_code, set_by) VALUES (?, ?, ?, ?)',
                    ac, part, prabhag, user)


# ------------------------------------------------------------------ CSV

def _parts(text: str, where: str) -> list[int]:
    out: list[int] = []
    for piece in filter(None, (p.strip() for p in re.split(r'[;,]', text or ''))):
        m = re.fullmatch(r'(\d+)\s*(?:-|–|to)\s*(\d+)', piece) or re.fullmatch(r'(\d+)', piece)
        if not m:
            raise LocalBodyError(f'{where}: "{piece}" is not a part number or range like 131-135')
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.lastindex == 2 else lo
        if hi < lo or hi - lo > 500:
            raise LocalBodyError(f'{where}: the range {piece} is not right')
        out += range(lo, hi + 1)
    return out


def import_csv(cur, text: str, ac: int, user: str | None) -> dict:
    """Adds (or finds) the gats, gans and prabhags in the CSV and links their villages and parts. All or nothing:
    the caller's transaction rolls back on the first mistake, reported with its line."""
    rows = list(csv.DictReader(io.StringIO(text.lstrip('﻿'))))
    if not rows:
        raise LocalBodyError('The file has no rows. Columns: level, name_en, name_mr, parent, villages, parts')
    header = {h.strip().lower() for h in rows[0]}
    missing = {'level', 'name_en', 'parent'} - header
    if missing:
        raise LocalBodyError(f'Columns missing: {", ".join(sorted(missing))}')

    # Names to codes: places in the database, and the ones this file adds as it goes
    names: dict[tuple[str, str], str] = {}

    def remember(level: str, code: str, *labels: str | None) -> None:
        for label in (code, *labels):
            if label:
                names.setdefault((level, label.strip().casefold()), code)

    for r in query("""SELECT code, level_code AS level, name_en, name_mr FROM dbo.geo_node WHERE active = 1
                      AND level_code IN ('tehsil', 'ulb', 'village', 'zp_group', 'ps_gan', 'prabhag')"""):
        remember(r['level'], r['code'], r['name_en'], r['name_mr'])
    for r in query("""SELECT a.geo_code AS code, g.level_code AS level, a.alias FROM dbo.geo_alias a
                      JOIN dbo.geo_node g ON g.code = a.geo_code WHERE g.level_code IN ('village', 'ulb')"""):
        remember(r['level'], r['code'], r['alias'])

    def find(levels: tuple[str, ...], label: str, where: str, what: str) -> str:
        for level in levels:
            code = names.get((level, label.strip().casefold()))
            if code:
                return code
        raise LocalBodyError(f'{where}: no {what} called "{label.strip()}"')

    counts = {'added': 0, 'found': 0, 'villages': 0, 'parts': 0}
    order = {'zp_group': 0, 'ps_gan': 1, 'prabhag': 2}
    parsed = []
    for i, raw in enumerate(rows, start=2):
        r = {(k or '').strip().lower(): (v or '').strip() for k, v in raw.items()}
        where = f'local_bodies.csv line {i}'
        if not any(r.values()):
            continue
        level = _LEVEL_WORDS.get(r.get('level', '').casefold())
        if level is None:
            raise LocalBodyError(f'{where}: level must be ZP gat, PS gan or Prabhag')
        if not r.get('name_en'):
            raise LocalBodyError(f'{where}: name_en is required')
        parsed.append((order[level], i, level, r, where))

    # Gats before gans before prabhags, so a gan can name a gat from further down the file
    for _, _, level, r, where in sorted(parsed, key=lambda x: (x[0], x[1])):
        parent = find(PARENT_LEVEL[level], r['parent'], where, ' or '.join(PARENT_LEVEL[level]))
        existing = cur.execute('SELECT code FROM dbo.geo_node WHERE level_code = ? AND parent_code = ? '
                               'AND name_en = ? AND active = 1', level, parent, r['name_en']).fetchone()
        if existing:
            code = existing[0]
            if r.get('name_mr'):
                cur.execute('UPDATE dbo.geo_node SET name_mr = ?, updated_at = SYSUTCDATETIME() WHERE code = ?',
                            r['name_mr'], code)
            counts['found'] += 1
        else:
            code = create(cur, level, r['name_en'], r.get('name_mr'), parent)
            counts['added'] += 1
        remember(level, code, r['name_en'], r.get('name_mr'))
        if level == 'ps_gan':
            for label in filter(None, (v.strip() for v in r.get('villages', '').split(';'))):
                set_gan(cur, find(('village',), label, where, 'village'), code, user)
                counts['villages'] += 1
        if level == 'prabhag':
            for part in _parts(r.get('parts', ''), where):
                set_prabhag(cur, ac, part, code, user)
                counts['parts'] += 1
    return counts


TEMPLATE = ('level,name_en,name_mr,parent,villages,parts\n'
            'ZP gat,Talegaon gat,तळेगाव गट,Sangamner tehsil,,\n'
            'PS gan,Talegaon gan,तळेगाव गण,Talegaon gat,Talegaon; Nimgaon Bhojapur,\n'
            'Prabhag,Prabhag 1,प्रभाग १,Sangamner Municipal Council,,131-134\n')
