"""
Data pack: an office's own public data as a folder of UTF-8 CSV files, loaded into its database.

This is how a new politician's constituency gets into Politex: whoever onboards the office fills these files
from public sources (ECI results, Census, the Collector's AC map, the LGD directory) and loads them with
`python -m app.cli --tenant CODE tenant load-pack <folder>`. `tenant export-pack` writes the same files from an
office, so an existing office is the template for the next (db/tenant/data-pack-template/ has empty ones).

Every file is optional; a pack can be loaded again (rows are matched by their key and updated). Nothing is
deleted, except the candidates of an election in candidates.csv, which are replaced by the file's.

  profile.json          the constituency profile; its acNumber must be the office's (a pack for another
                        constituency is refused)
  sources.csv           source_id, title, publisher, url, retrieved_on, notes: where each row came from
                        (source 1's notes are shown as the area the constituency covers)
  parties.csv           code, name_en, name_mr, note
  geography.csv         code, level, parent, name_en, name_mr, name_hi, lgd_code, census_code, ec_code,
                        voter_count, latitude, longitude, source_id, aliases (alternative spellings, separated
                        by |). Levels: tehsil, ulb, zp_group, ps_gan, gp, prabhag, village, booth
  boundaries.geojson    FeatureCollection; a feature with properties.code outlines that place, one with
                        properties.circle outlines that revenue circle
  circles.csv           code, name_en, name_mr, colour (#rrggbb), sort_order: revenue circles (mahsul mandal)
  ac_villages.csv       geo_code, circle_code, part_from, part_to, source_id: the constituency's villages with
                        their circle and polling station (part) numbers
  elections.csv         type (AC or PC), constituency_no, constituency_name, reservation, year,
                        registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id
  candidates.csv        type, constituency_no, year, position, candidate_name, party_code, votes, reported_pct,
                        is_winner
  representatives.csv   office (MLA or MP), constituency_name, election_year, full_name, party_code, is_current,
                        notes, source_id
  pc_segments.csv       pc_name, ac_no, ac_name, reservation, mla_name, party_code, source_id
  facts.csv             fact_key, label, area, value_num, value_text, unit, as_of_year, sort_order, source_id
  departments.csv       code, name_en, name_mr, name_hi, head_designation, head_name, email, phone
  local_bodies.csv      level (ZP gat, PS gan, Prabhag), name_en, name_mr, parent, villages, parts: the State
                        Election Commission's gats, gans and prabhags with their villages and parts
                        (app/services/local_bodies.py)

The whole pack loads in one transaction: a mistake in any file (with its file and line) loads nothing.
"""

import csv
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pyodbc

from app.core.db import query, query_one, transaction
from app.services import local_bodies


class PackError(Exception):
    pass


@dataclass(frozen=True)
class Col:
    csv: str
    db: str
    kind: str = 'str'          # str, int, dec, date, bool
    required: bool = False


@dataclass(frozen=True)
class Table:
    file: str
    table: str
    key: tuple[str, ...]       # db columns
    cols: tuple[Col, ...]
    order_by: str


def _c(name: str, kind: str = 'str', required: bool = False, db: str | None = None) -> Col:
    return Col(name, db or name, kind, required)


SOURCES = Table('sources.csv', 'dbo.data_source', ('source_id',), (
    _c('source_id', 'int', True), _c('title', required=True), _c('publisher', required=True),
    _c('url', required=True), _c('retrieved_on', 'date', True), _c('notes')), 'source_id')
PARTIES = Table('parties.csv', 'dbo.party', ('code',), (
    _c('code', required=True), _c('name_en', required=True), _c('name_mr'),
    _c('note')), 'code')
CIRCLES = Table('circles.csv', 'dbo.revenue_circle', ('code',), (
    _c('code', required=True), _c('name_en', required=True), _c('name_mr'), _c('colour', required=True),
    _c('sort_order', 'int', True)), 'sort_order, code')
REPRESENTATIVES = Table('representatives.csv', 'dbo.representative',
                        ('office', 'constituency_name', 'election_year', 'full_name'), (
    _c('office', required=True), _c('constituency_name', required=True), _c('election_year', 'int', True),
    _c('full_name', required=True), _c('party_code', required=True), _c('is_current', 'bool'), _c('notes'),
    _c('source_id', 'int', True)), 'office, election_year, full_name')
PC_SEGMENTS = Table('pc_segments.csv', 'dbo.pc_segment', ('pc_name', 'ac_no'), (
    _c('pc_name', required=True), _c('ac_no', 'int', True), _c('ac_name', required=True), _c('reservation'),
    _c('mla_name'), _c('party_code'), _c('source_id', 'int', True)), 'pc_name, ac_no')
FACTS = Table('facts.csv', 'dbo.constituency_fact', ('fact_key',), (
    _c('fact_key', required=True), _c('label', required=True), _c('area', required=True), _c('value_num', 'dec'),
    _c('value_text'), _c('unit'), _c('as_of_year', 'int'), _c('sort_order', 'int', True),
    _c('source_id', 'int', True)), 'sort_order')
DEPARTMENTS = Table('departments.csv', 'dbo.department', ('code',), (
    _c('code', required=True), _c('name_en', required=True), _c('name_mr'), _c('name_hi'), _c('head_designation'),
    _c('head_name'), _c('email'), _c('phone')), 'code')
GEOGRAPHY = Table('geography.csv', 'dbo.geo_node', ('code',), (
    _c('code', required=True), _c('level', required=True, db='level_code'), _c('parent', db='parent_code'),
    _c('name_en', required=True), _c('name_mr'), _c('name_hi'), _c('lgd_code'), _c('census_code'), _c('ec_code'),
    _c('voter_count', 'int'), _c('latitude', 'dec'), _c('longitude', 'dec'), _c('source_id', 'int')), 'code')
AC_VILLAGES = Table('ac_villages.csv', 'dbo.ac_village', ('ac_no', 'geo_code'), (
    _c('geo_code', required=True), _c('circle_code', required=True), _c('part_from', 'int'), _c('part_to', 'int'),
    _c('source_id', 'int')), 'geo_code')
ELECTIONS = Table('elections.csv', 'dbo.election', ('election_type', 'constituency_no', 'year'), (
    _c('type', required=True, db='election_type'), _c('constituency_no', 'int'),
    _c('constituency_name', required=True), _c('reservation'), _c('year', 'int', True),
    _c('registered_electors', 'int'), _c('votes_polled', 'int'), _c('valid_votes', 'int'), _c('turnout_pct', 'dec'),
    _c('margin', 'int'), _c('seats', 'int'), _c('notes'), _c('source_id', 'int', True)), 'year, election_type')
CANDIDATES = Table('candidates.csv', 'dbo.election_candidate', ('election_id', 'position'), (
    _c('type', required=True), _c('constituency_no', 'int'), _c('year', 'int', True), _c('position', 'int', True),
    _c('candidate_name', required=True), _c('party_code', required=True), _c('votes', 'int', True),
    _c('reported_pct', 'dec'), _c('is_winner', 'bool')), '')

# Simple tables in load order (parents first); geography, villages, elections and candidates have their own code
SIMPLE = (SOURCES, PARTIES, DEPARTMENTS, CIRCLES, REPRESENTATIVES, PC_SEGMENTS, FACTS)

PROFILE_FIELDS = {  # profile.json -> dbo.constituency
    'acNumber': 'ac_number', 'name': 'name_en', 'nameHi': 'name_hi', 'nameMr': 'name_mr', 'district': 'district_en',
    'districtMr': 'district_mr', 'lokSabha': 'lok_sabha', 'state': 'state', 'reservation': 'reservation',
    'mlaName': 'mla_name', 'officeAddress': 'office_address', 'officePhone': 'office_phone'}


# ------------------------------------------------------------------ reading

def _value(col: Col, raw: str | None, where: str) -> Any:
    raw = (raw or '').strip()
    if raw == '':
        if col.required:
            raise PackError(f'{where}: {col.csv} is required')
        return None
    try:
        if col.kind == 'int':
            return int(raw)
        if col.kind == 'dec':
            return Decimal(raw)
        if col.kind == 'date':
            return date.fromisoformat(raw)
        if col.kind == 'bool':
            if raw.lower() not in ('1', '0', 'true', 'false', 'yes', 'no', 'y', 'n'):
                raise ValueError
            return raw.lower() in ('1', 'true', 'yes', 'y')
    except (ValueError, InvalidOperation):
        raise PackError(f'{where}: {col.csv} "{raw}" is not a {col.kind}') from None
    return raw


def _read(folder: Path, spec: Table, extra: tuple[str, ...] = ()) -> list[dict]:
    path = folder / spec.file
    if not path.exists():
        return []
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        header = [h.strip() for h in reader.fieldnames or []]
        missing = [c.csv for c in spec.cols if c.required and c.csv not in header]
        if missing:
            raise PackError(f'{spec.file}: missing columns {", ".join(missing)}')
        rows = []
        for line, raw in enumerate(reader, start=2):
            raw = {(k or '').strip(): v for k, v in raw.items()}
            if not any((v or '').strip() for v in raw.values() if isinstance(v, str)):
                continue
            where = f'{spec.file} line {line}'
            row = {c.db: _value(c, raw.get(c.csv), where) for c in spec.cols}
            for name in extra:
                row[name] = (raw.get(name) or '').strip()
            row['_where'] = where
            rows.append(row)
    return rows


# ------------------------------------------------------------------ writing

def _upsert(cur, table: str, key: tuple[str, ...], row: dict) -> str:
    cols = [k for k in row if not k.startswith('_')]
    data = [c for c in cols if c not in key]
    match = ' AND '.join(f'({k} = ? OR ({k} IS NULL AND ? IS NULL))' for k in key)
    match_params = [p for k in key for p in (row[k], row[k])]
    if data:
        cur.execute(f'UPDATE {table} SET {", ".join(f"{c} = ?" for c in data)} WHERE {match}',
                    *[row[c] for c in data], *match_params)
        if cur.rowcount:
            return 'updated'
    elif cur.execute(f'SELECT 1 FROM {table} WHERE {match}', *match_params).fetchone():
        return 'same'
    cur.execute(f'INSERT INTO {table} ({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))})',
                *[row[c] for c in cols])
    return 'added'


def _tally(counts: dict, name: str, outcome: str) -> None:
    counts.setdefault(name, {'added': 0, 'updated': 0, 'same': 0})[outcome] += 1


def _run(cur, what: str, where: str, fn):
    try:
        return fn()
    except PackError:
        raise
    except Exception as error:  # database refused the row: say which
        raise PackError(f'{where}: {what} refused by the database: {error}') from error


def load(folder: Path) -> dict:
    """Loads every file of the pack into the current office's database. Returns counts per file."""
    folder = Path(folder)
    if not folder.is_dir():
        raise PackError(f'{folder} is not a folder')
    office = query_one('SELECT TOP 1 ac_number FROM dbo.constituency WHERE active = 1 ORDER BY ac_number')
    if office is None:
        raise PackError('This office has no constituency profile. Create the office with `tenant create`.')
    ac_no = office['ac_number']

    profile = {}
    if (folder / 'profile.json').exists():
        profile = json.loads((folder / 'profile.json').read_text(encoding='utf-8-sig'))
        # Blank fields (as in the template) leave the profile as it is
        profile = {k: v for k, v in profile.items() if v not in (None, '')}
        if int(profile.get('acNumber', ac_no)) != ac_no:
            raise PackError(f'profile.json is for AC {profile["acNumber"]}, this office is AC {ac_no}. '
                            'Wrong pack or wrong office.')
    tables = {spec.file: _read(folder, spec) for spec in SIMPLE}
    geography = _read(folder, GEOGRAPHY, extra=('aliases',))
    villages = _read(folder, AC_VILLAGES)
    elections = _read(folder, ELECTIONS)
    candidates = _read(folder, CANDIDATES)
    boundaries = _boundaries(folder)
    local_file = folder / 'local_bodies.csv'
    local_text = local_file.read_text(encoding='utf-8-sig') if local_file.exists() else ''
    if len(local_text.strip().splitlines()) < 2:   # missing, or only the header (as in the template)
        local_text = ''
    for e in elections + candidates:
        kind = e.get('election_type') or e.get('type')
        if kind not in ('AC', 'PC'):
            raise PackError(f"{e['_where']}: type must be AC or PC")
    if not any([profile, geography, villages, elections, candidates, local_text, *boundaries.values(),
                *tables.values()]):
        raise PackError(f'No pack files in {folder} (see app/services/data_pack.py for the names)')

    counts: dict[str, dict] = {}
    with transaction() as cur:
        if profile:
            fields = {PROFILE_FIELDS[k]: v for k, v in profile.items() if k in PROFILE_FIELDS and k != 'acNumber'}
            if fields:
                cur.execute(f'UPDATE dbo.constituency SET {", ".join(f"{c} = ?" for c in fields)}, '
                            f'updated_at = SYSUTCDATETIME() WHERE ac_number = ?', *fields.values(), ac_no)
                _tally(counts, 'profile.json', 'updated')
        for spec in SIMPLE:
            for row in tables[spec.file]:
                outcome = _run(cur, spec.table, row['_where'], lambda: _upsert(cur, spec.table, spec.key, row))
                _tally(counts, spec.file, outcome)
        _load_geography(cur, geography, counts)
        for code, geometry in boundaries.get('code', {}).items():
            changed = _long_text(cur, 'UPDATE dbo.geo_node SET boundary_geojson = ?, updated_at = SYSUTCDATETIME() '
                                      'WHERE code = ?', geometry, code)
            if not changed:
                raise PackError(f'boundaries.geojson: no place with the code {code}')
            _tally(counts, 'boundaries.geojson', 'updated')
        for code, geometry in boundaries.get('circle', {}).items():
            changed = _long_text(cur, 'UPDATE dbo.revenue_circle SET boundary_geojson = ? WHERE code = ?',
                                 geometry, code)
            if not changed:
                raise PackError(f'boundaries.geojson: no revenue circle with the code {code}')
            _tally(counts, 'boundaries.geojson', 'updated')
        for row in villages:
            row = {'ac_no': ac_no, **row}
            _tally(counts, AC_VILLAGES.file, _run(cur, 'village', row['_where'],
                                                  lambda: _upsert(cur, AC_VILLAGES.table, AC_VILLAGES.key, row)))
        _load_elections(cur, elections, candidates, counts)
        if local_text:
            try:
                for outcome, n in local_bodies.import_csv(cur, local_text, ac_no, None).items():
                    counts.setdefault('local_bodies.csv', {})[outcome] = n
            except local_bodies.LocalBodyError as error:
                raise PackError(str(error)) from error
    return counts


def _long_text(cur, sql: str, text: str, code: str) -> int:
    """An outline is longer than 4,000 characters: sent as NVARCHAR(MAX), not the legacy NTEXT the driver would
    choose, which a UTF-8 database refuses."""
    cur.setinputsizes([(pyodbc.SQL_WVARCHAR, 0, 0), (pyodbc.SQL_WVARCHAR, 40, 0)])
    return cur.execute(sql, text, code).rowcount


def _load_geography(cur, rows: list[dict], counts: dict) -> None:
    """Places, parents first (a parent may be earlier in the file, later in it, or already in the database)."""
    if not rows:
        return
    by_code = {}
    for r in rows:
        if r['code'] in by_code:
            raise PackError(f"{r['_where']}: the code {r['code']} is listed twice")
        by_code[r['code']] = r
    levels = {r['code'] for r in query('SELECT code FROM dbo.geo_level')}
    existing = {r['code'] for r in query('SELECT code FROM dbo.geo_node')}
    done: set[str] = set()

    def place(code: str, trail: tuple[str, ...] = ()) -> None:
        if code in done:
            return
        r = by_code[code]
        if r['level_code'] not in levels:
            raise PackError(f"{r['_where']}: level {r['level_code']} is not one of {', '.join(sorted(levels))}")
        parent = r['parent_code']
        if parent:
            if parent in trail:
                raise PackError(f"{r['_where']}: {code} is inside itself (through {parent})")
            if parent in by_code:
                place(parent, (*trail, code))
            elif parent not in existing:
                raise PackError(f"{r['_where']}: parent {parent} is neither in geography.csv nor in the database")
        row = {k: v for k, v in r.items() if k != 'aliases'}
        _tally(counts, GEOGRAPHY.file, _run(cur, 'place', r['_where'],
                                            lambda: _upsert(cur, GEOGRAPHY.table, GEOGRAPHY.key, row)))
        for alias in filter(None, (a.strip() for a in r['aliases'].split('|'))):
            if not cur.execute('SELECT 1 FROM dbo.geo_alias WHERE geo_code = ? AND alias = ?', code, alias).fetchone():
                cur.execute("INSERT INTO dbo.geo_alias (geo_code, alias, lang_code) VALUES (?, ?, "
                            "CASE WHEN ? LIKE N'%[ऀ-ॿ]%' THEN 'MR' ELSE 'EN' END)", code, alias[:200], alias)
                _tally(counts, 'geography.csv aliases', 'added')
        done.add(code)

    for code in by_code:
        place(code)


def _load_elections(cur, elections: list[dict], candidates: list[dict], counts: dict) -> None:
    for row in elections:
        row.setdefault('seats', 1)
        if row['seats'] is None:
            row['seats'] = 1
        _tally(counts, ELECTIONS.file, _run(cur, 'election', row['_where'],
                                            lambda: _upsert(cur, ELECTIONS.table, ELECTIONS.key, row)))
    by_election: dict[int, list[dict]] = {}
    for c in candidates:
        found = cur.execute("""SELECT election_id FROM dbo.election WHERE election_type = ? AND year = ?
                                 AND (constituency_no = ? OR (constituency_no IS NULL AND ? IS NULL))""",
                            c['type'], c['year'], c['constituency_no'], c['constituency_no']).fetchone()
        if found is None:
            raise PackError(f"{c['_where']}: no {c['type']} election of {c['year']} for constituency "
                            f"{c['constituency_no']} (add it to elections.csv)")
        by_election.setdefault(found[0], []).append(c)
    for election_id, rows in by_election.items():
        cur.execute('DELETE FROM dbo.election_candidate WHERE election_id = ?', election_id)
        for c in rows:
            _run(cur, 'candidate', c['_where'], lambda: cur.execute(
                """INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes,
                                                       reported_pct, is_winner) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                election_id, c['position'], c['candidate_name'], c['party_code'], c['votes'], c['reported_pct'],
                bool(c['is_winner'])))
            _tally(counts, CANDIDATES.file, 'added')


def _boundaries(folder: Path) -> dict[str, dict[str, str]]:
    path = folder / 'boundaries.geojson'
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except json.JSONDecodeError as error:
        raise PackError(f'boundaries.geojson: not JSON ({error})') from None
    out: dict[str, dict[str, str]] = {'code': {}, 'circle': {}}
    for n, feature in enumerate(data.get('features') or [], start=1):
        props, geometry = feature.get('properties') or {}, feature.get('geometry')
        if not geometry or geometry.get('type') not in ('Polygon', 'MultiPolygon'):
            raise PackError(f'boundaries.geojson feature {n}: geometry must be a Polygon or MultiPolygon')
        target = 'code' if props.get('code') else 'circle' if props.get('circle') else None
        if target is None:
            raise PackError(f'boundaries.geojson feature {n}: properties need "code" (a place) or "circle"')
        out[target][props[target]] = json.dumps(geometry, separators=(',', ':'))
    return out


# ------------------------------------------------------------------ export

def export(folder: Path) -> dict[str, int]:
    """Writes the current office's public data as a pack (no users, complaints, voters or families)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    written: dict[str, int] = {}
    p = query_one('SELECT TOP 1 * FROM dbo.constituency WHERE active = 1 ORDER BY ac_number')
    if p:
        profile = {k: p[v] for k, v in PROFILE_FIELDS.items() if p.get(v) is not None}
        (folder / 'profile.json').write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding='utf-8')
        written['profile.json'] = 1

    def write(spec: Table, rows: list[dict]) -> None:
        if not rows:
            return
        with (folder / spec.file).open('w', encoding='utf-8', newline='') as f:
            w = csv.writer(f)
            names = [c.csv for c in spec.cols] + (['aliases'] if spec is GEOGRAPHY else [])
            w.writerow(names)
            for r in rows:
                w.writerow(['' if r.get(n) is None else _text(r[n]) for n in names])
        written[spec.file] = len(rows)

    def select(spec: Table, sql_from: str | None = None) -> list[dict]:
        cols = ', '.join(f'{c.db} AS [{c.csv}]' for c in spec.cols)
        return query(f'SELECT {cols} FROM {sql_from or spec.table} ORDER BY {spec.order_by}')

    for spec in SIMPLE:
        write(spec, select(spec))
    aliases: dict[str, list[str]] = {}
    for a in query('SELECT geo_code, alias FROM dbo.geo_alias ORDER BY alias_id'):
        aliases.setdefault(a['geo_code'], []).append(a['alias'])
    # The constituency itself is made with the office
    places = [r for r in select(GEOGRAPHY) if r['level'] != 'constituency' or r['parent']]
    for r in places:
        r['aliases'] = '|'.join(aliases.get(r['code'], []))
    write(GEOGRAPHY, places)
    write(AC_VILLAGES, select(AC_VILLAGES, f'{AC_VILLAGES.table} WHERE ac_no = {int(p["ac_number"])}' if p else None))
    write(ELECTIONS, select(ELECTIONS))
    write(CANDIDATES, query("""SELECT e.election_type AS type, e.constituency_no, e.year, c.position,
                                      c.candidate_name, c.party_code, c.votes, c.reported_pct, c.is_winner
                               FROM dbo.election_candidate c JOIN dbo.election e ON e.election_id = c.election_id
                               ORDER BY e.year, e.election_type, c.position"""))
    features = [{'type': 'Feature', 'properties': {'code': r['code']}, 'geometry': json.loads(r['g'])}
                for r in query('SELECT code, boundary_geojson AS g FROM dbo.geo_node '
                               "WHERE boundary_geojson IS NOT NULL AND level_code <> 'constituency' ORDER BY code")]
    features += [{'type': 'Feature', 'properties': {'circle': r['code']}, 'geometry': json.loads(r['g'])}
                 for r in query('SELECT code, boundary_geojson AS g FROM dbo.revenue_circle '
                                'WHERE boundary_geojson IS NOT NULL ORDER BY code')]
    constituency_outline = query_one("SELECT code, boundary_geojson AS g FROM dbo.geo_node "
                                     "WHERE level_code = 'constituency' AND boundary_geojson IS NOT NULL")
    if constituency_outline:
        features.append({'type': 'Feature', 'properties': {'code': constituency_outline['code']},
                         'geometry': json.loads(constituency_outline['g'])})
    if features:
        (folder / 'boundaries.geojson').write_text(
            json.dumps({'type': 'FeatureCollection', 'features': features}, ensure_ascii=False,
                       separators=(',', ':')), encoding='utf-8')
        written['boundaries.geojson'] = len(features)
    return written


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return '1' if value else '0'
    if isinstance(value, float):
        return format(Decimal(str(value)).normalize(), 'f')
    return str(value)
