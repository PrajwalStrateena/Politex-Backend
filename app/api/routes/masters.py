"""
Masters. Same contract as ems-frontend/src/api/mastersApi.ts:

GET /api/masters/{key}?page=&pageSize=&sort=&search=&filter.<field>=   -> {items, page, pageSize, total}
GET /api/masters/{key}/options?filter.<field>=                          -> [{value, label}]
GET /api/masters/{key}/{id}
GET /api/masters/geography/{parentId|root}/children
GET /api/masters/geography/{id}/path
GET /api/masters/geography/search?q=

POST   /api/masters/{key}                    create (409 DUPLICATE_CODE)
PUT    /api/masters/{key}/{id}               update (the code cannot change)
POST   /api/masters/{key}/{id}/activate | /deactivate
DELETE /api/masters/{key}/{id}               only when nothing uses it (409 IN_USE)
POST   /api/masters/{key}/import             {rows: [{line, data}]}, upsert by code -> {created, updated, failed}
POST   /api/masters/geography/{id}/move      {parentId}

Masters are small (hundreds of rows), so each request loads the whole master and
searches, filters, sorts and pages in Python, exactly as the old in-memory mock did.
Statuses, languages and complaints are not editable here (complaints: /api/complaints).

Reading needs a signed-in user. Writing needs masters.manage, or users.manage for users and
roles. Staff and karyakarta mobile numbers are masked unless the role holds pii.reveal; a
masked value sent back on save means "unchanged".
"""

import locale
from collections.abc import Callable
from typing import Any

import pyodbc
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.core.auth import CurrentUser, audit, current_user, end_all_sessions
from app.core.db import query, sql_error_number, transaction
from app.core.errors import ApiProblem, invalid, not_found

router = APIRouter(prefix='/masters', tags=['masters'])


def _name(row: dict, prefix: str = 'name') -> dict:
    return {'en': row.pop(f'{prefix}_en'), 'hi': row.pop(f'{prefix}_hi', None), 'mr': row.pop(f'{prefix}_mr', None)}


def _rows(sql: str, shape: Callable[[dict], dict] | None = None) -> list[dict]:
    out = []
    for row in query(sql):
        row = shape(row) if shape else row
        row['id'] = row['code']
        row['active'] = bool(row.get('active', True))
        row.setdefault('usageCount', 0)
        out.append(row)
    return out


def _local_named(row: dict) -> dict:
    row['name'] = _name(row)
    return row


def _constituency() -> list[dict]:
    def shape(r: dict) -> dict:
        r['name'] = _name(r)
        return r

    return _rows(
        """SELECT code, ac_number AS acNumber, name_en, name_hi, name_mr, district_en AS district,
                  lok_sabha AS lokSabha, state, reservation, mla_name AS mlaName,
                  office_phone AS officePhone, office_address AS officeAddress, active, updated_at AS updatedAt
           FROM dbo.constituency""",
        shape,
    )


def _geography() -> list[dict]:
    return _rows(
        """SELECT g.code, g.level_code AS level, g.parent_code AS parentId, p.name_en AS parentName,
                  g.name_en, g.name_hi, g.name_mr, g.lgd_code AS lgdCode, g.census_code AS censusCode,
                  g.ec_code AS ecCode, g.voter_count AS voterCount, g.latitude, g.longitude,
                  g.active, g.updated_at AS updatedAt,
                  (SELECT COUNT(*) FROM dbo.geo_node c WHERE c.parent_code = g.code) AS childCount,
                  (SELECT COUNT(*) FROM dbo.geo_node c WHERE c.parent_code = g.code)
                + (SELECT COUNT(*) FROM dbo.complaint c WHERE c.geo_code = g.code)
                + (SELECT COUNT(*) FROM dbo.cadre c
                   WHERE g.code IN (c.zp_group, c.ps_gan, c.gp, c.booth)) AS usageCount
           FROM dbo.geo_node g LEFT JOIN dbo.geo_node p ON p.code = g.parent_code""",
        _local_named,
    )


def _department() -> list[dict]:
    return _rows(
        """SELECT d.code, d.name_en, d.name_hi, d.name_mr,
                  COALESCE(d.head_name, d.head_designation) AS headName, d.phone, d.email, d.active,
                  d.updated_at AS updatedAt,
                  (SELECT COUNT(*) FROM dbo.complaint c WHERE c.department_code = d.code)
                + (SELECT COUNT(*) FROM dbo.complaint_category k WHERE k.default_department = d.code) AS usageCount
           FROM dbo.department d""",
        _local_named,
    )


def _priority() -> list[dict]:
    return _rows(
        """SELECT p.code, p.name_en, p.name_hi, p.name_mr, p.level, p.sla_hours AS slaHours, p.active,
                  p.updated_at AS updatedAt,
                  (SELECT COUNT(*) FROM dbo.complaint c WHERE c.priority_code = p.code)
                + (SELECT COUNT(*) FROM dbo.complaint_category k WHERE k.default_priority = p.code) AS usageCount
           FROM dbo.priority p""",
        _local_named,
    )


def _category() -> list[dict]:
    return _rows(
        """SELECT k.code, k.name_en, k.name_hi, k.name_mr, k.default_department AS departmentId,
                  d.name_en AS departmentName, k.default_priority AS priorityId, p.name_en AS priorityName,
                  k.keywords, k.active, k.updated_at AS updatedAt,
                  (SELECT COUNT(*) FROM dbo.complaint c WHERE c.category_code = k.code) AS usageCount
           FROM dbo.complaint_category k
           JOIN dbo.department d ON d.code = k.default_department
           JOIN dbo.priority p ON p.code = k.default_priority""",
        _local_named,
    )


def _status() -> list[dict]:
    return _rows(
        """SELECT s.code, s.name_en, s.name_hi, s.name_mr, s.sort_order AS [order], s.is_final AS isFinal,
                  s.active, (SELECT COUNT(*) FROM dbo.complaint c WHERE c.status_code = s.code) AS usageCount
           FROM dbo.complaint_status s""",
        _local_named,
    )


def _language() -> list[dict]:
    return _rows(
        """SELECT l.code, l.name_en, l.name_hi, l.name_mr, l.script, l.native_name AS nativeName, l.active,
                  l.updated_at AS updatedAt,
                  (SELECT COUNT(*) FROM dbo.complaint c WHERE c.language_code = l.code) AS usageCount
           FROM dbo.language l""",
        _local_named,
    )


def _role() -> list[dict]:
    perms: dict[str, list[str]] = {}
    for r in query('SELECT role_code, permission_code FROM dbo.role_permission ORDER BY permission_code'):
        perms.setdefault(r['role_code'], []).append(r['permission_code'])

    def shape(r: dict) -> dict:
        r['permissions'] = perms.get(r['code'], [])
        return r

    return _rows(
        """SELECT r.code, r.name_en AS name, r.active, r.updated_at AS updatedAt,
                  (SELECT COUNT(*) FROM dbo.app_user u WHERE u.role_code = r.code) AS usageCount
           FROM dbo.role r""",
        shape,
    )


def _user() -> list[dict]:
    return _rows(
        """SELECT u.code, u.full_name AS name, u.email, u.mobile, u.role_code AS roleId, r.name_en AS roleName,
                  u.department_code AS departmentId, d.name_en AS departmentName, u.active, u.updated_at AS updatedAt,
                  u.geo_scope AS geoScope, gs.name_en AS geoScopeName,
                  CAST(CASE WHEN u.password_hash IS NULL THEN 0 ELSE 1 END AS BIT) AS hasPassword,
                  u.must_change_password AS mustChangePassword, u.last_login_at AS lastLoginAt,
                  u.locked_until AS lockedUntil,
                  (SELECT COUNT(*) FROM dbo.complaint c WHERE c.assigned_user = u.code)
                + (SELECT COUNT(*) FROM dbo.complaint c WHERE c.created_by = u.code)
                + (SELECT COUNT(*) FROM dbo.complaint_event e WHERE e.created_by = u.code) AS usageCount
           FROM dbo.app_user u JOIN dbo.role r ON r.code = u.role_code
           LEFT JOIN dbo.department d ON d.code = u.department_code
           LEFT JOIN dbo.geo_node gs ON gs.code = u.geo_scope"""
    )


def _cadre() -> list[dict]:
    return _rows(
        """SELECT c.code, c.full_name AS name, c.designation,
                  c.zp_group AS zpGroupId, z.name_en AS zpGroupName, c.ps_gan AS psGanId, s.name_en AS psGanName,
                  c.gp AS gpId, g.name_en AS gpName, c.booth AS boothId, b.name_en AS boothName,
                  c.mobile, c.joined_on AS joinedOn, c.active, c.updated_at AS updatedAt,
                  (SELECT COUNT(*) FROM dbo.complaint k WHERE k.assigned_cadre = c.code) AS usageCount
           FROM dbo.cadre c
           LEFT JOIN dbo.geo_node z ON z.code = c.zp_group
           LEFT JOIN dbo.geo_node s ON s.code = c.ps_gan
           LEFT JOIN dbo.geo_node g ON g.code = c.gp
           LEFT JOIN dbo.geo_node b ON b.code = c.booth"""
    )


def _complaint() -> list[dict]:
    def shape(r: dict) -> dict:
        r['active'] = True
        return r

    return _rows(
        """SELECT ticket_no AS code, category_code AS categoryId, category_name AS categoryName,
                  department_code AS departmentId, department_name AS departmentName,
                  priority_code AS priorityId, priority_name AS priorityName,
                  status_code AS statusId, status_name AS statusName,
                  geo_code AS geoId, place_name AS geoName, ward_code AS wardId, ward_name AS wardName,
                  description, received_at AS receivedAt, updated_at AS updatedAt
           FROM dbo.vw_complaint_list""",
        shape,
    )


def _alert_rule() -> list[dict]:
    """Alert thresholds the office tunes (dbo.usp_run_alert_rules reads them every hour)."""
    return _rows(
        """SELECT r.code, r.name_en AS name, r.rule_type AS ruleType, r.window_days AS windowDays,
                  r.threshold_pct AS thresholdPct, r.min_count AS minCount, r.stale_days AS staleDays,
                  r.severity, r.active, r.updated_at AS updatedAt,
                  (SELECT COUNT(*) FROM dbo.alert a WHERE a.rule_code = r.code) AS usageCount
           FROM dbo.alert_rule r""",
    )


LOADERS: dict[str, Callable[[], list[dict]]] = {
    'constituency': _constituency,
    'geography': _geography,
    'department': _department,
    'priority': _priority,
    'category': _category,
    'status': _status,
    'language': _language,
    'role': _role,
    'user': _user,
    'cadre': _cadre,
    'complaint': _complaint,
    'alertRule': _alert_rule,
}


def _load(key: str) -> list[dict]:
    loader = LOADERS.get(key)
    if loader is None:
        raise HTTPException(status_code=404, detail=f'Unknown master "{key}"')
    return loader()


# ---------------------------------------------------------------- list helpers (same rules as the old mock)

def _read_path(row: dict, path: str) -> Any:
    value: Any = row
    for part in path.split('.'):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return ' '.join(_text(v) for v in value)
    if isinstance(value, dict):
        return ' '.join(_text(v) for v in value.values())
    return ''


def _as_param(value: Any) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return '' if value is None else str(value)


def _matches(value: Any, wanted: str) -> bool:
    if isinstance(value, list):
        return wanted in [_as_param(v) for v in value]
    return _as_param(value) == wanted


def _display(row: dict) -> str:
    name = row.get('name')
    if isinstance(name, dict):
        return name.get('en') or row['code']
    return name or row['code']


def _sort_key(value: Any) -> tuple:
    if value is None or value == '':
        return (2, 0, '')
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (0, value, '')
    return (1, 0, locale.strxfrm(str(value).casefold()))


def _filters(request: Request) -> dict[str, str]:
    return {k[len('filter.'):]: v for k, v in request.query_params.items() if k.startswith('filter.')}


def _apply_filters(rows: list[dict], filters: dict[str, str]) -> list[dict]:
    return [r for r in rows if all(_matches(_read_path(r, f), w) for f, w in filters.items())]


# ---------------------------------------------------------------- geography routes (before /{key}/{id})

def _path(nodes: dict[str, dict], node_id: str) -> list[dict]:
    path, node = [], nodes.get(node_id)
    while node:
        path.insert(0, node)
        node = nodes.get(node['parentId']) if node['parentId'] else None
    return path


@router.get('/geography/search')
def geo_search(q: str = '') -> list[dict]:
    needle = q.strip().casefold()
    rows = _load('geography')
    nodes = {r['id']: r for r in rows}
    hits = [r for r in rows if needle and needle in _text([r['code'], r['name']]).casefold()]
    hits.sort(key=lambda r: _sort_key(_display(r)))
    return [{**r, 'path': ' › '.join(_display(p) for p in _path(nodes, r['id'])[:-1])} for r in hits[:30]]


@router.get('/geography/{parent_id}/children')
def geo_children(parent_id: str) -> list[dict]:
    wanted = None if parent_id == 'root' else parent_id
    rows = [r for r in _load('geography') if r['parentId'] == wanted]
    return sorted(rows, key=lambda r: _sort_key(_display(r)))


@router.get('/geography/{node_id}/path')
def geo_path(node_id: str) -> list[dict]:
    nodes = {r['id']: r for r in _load('geography')}
    if node_id not in nodes:
        raise HTTPException(status_code=404, detail=f'geography "{node_id}" not found')
    return _path(nodes, node_id)


# ---------------------------------------------------------------- masking and write access

_MASKED_FIELDS = ('mobile',)


def _masked(rows: list[dict], user: CurrentUser) -> list[dict]:
    if user.can('pii.reveal'):
        return rows
    out = []
    for row in rows:
        row = dict(row)
        for field in _MASKED_FIELDS:
            if row.get(field):
                row[field] = '******' + str(row[field])[-4:]
        out.append(row)
    return out


def _check_write(key: str, user: CurrentUser, request: Request) -> None:
    needed = 'users.manage' if key in ('user', 'role') else 'masters.manage'
    if not user.can(needed):
        audit('DENIED', 'permission', needed, user.code, request, request.url.path[:300])
        raise ApiProblem(403, 'FORBIDDEN', 'Your role does not allow changing this list.', {'missing': [needed]})


# ---------------------------------------------------------------- generic routes

@router.get('/{key}')
def list_master(key: str, request: Request, page: int = 0, pageSize: int = 25, sort: str | None = None,
                search: str | None = None, user: CurrentUser = Depends(current_user)) -> dict:
    rows = _masked(_load(key), user)
    needle = (search or '').strip().casefold()
    if needle:
        rows = [r for r in rows if needle in _text(r).casefold()]
    rows = _apply_filters(rows, _filters(request))
    if sort:
        field = sort.lstrip('-')
        present = [r for r in rows if _read_path(r, field) not in (None, '')]
        missing = [r for r in rows if _read_path(r, field) in (None, '')]
        present.sort(key=lambda r: _sort_key(_read_path(r, field)), reverse=sort.startswith('-'))
        rows = present + missing
    page, pageSize = max(page, 0), min(max(pageSize, 1), 500)
    start = page * pageSize
    return {'items': rows[start:start + pageSize], 'page': page, 'pageSize': pageSize, 'total': len(rows)}


@router.get('/{key}/options')
def master_options(key: str, request: Request) -> list[dict]:
    rows = _apply_filters([r for r in _load(key) if r['active']], _filters(request))
    rows.sort(key=lambda r: _sort_key(_display(r)))
    return [{'value': r['id'], 'label': _display(r)} for r in rows]


@router.get('/{key}/{record_id}')
def get_master(key: str, record_id: str, user: CurrentUser = Depends(current_user)) -> dict:
    for row in _masked(_load(key), user):
        if row['id'] == record_id:
            return row
    raise HTTPException(status_code=404, detail=f'{key} "{record_id}" not found')


# ---------------------------------------------------------------- writes

class Spec:
    """How a master's API fields map to its table. `local` fields are {en, hi, mr} names."""

    def __init__(self, table: str, columns: dict[str, str], local: str | None = None, required: tuple = (),
                 ints: tuple = (), create: bool = True, delete: bool = True):
        self.table, self.columns, self.local, self.required = table, columns, local, required
        self.ints, self.can_create, self.can_delete = ints, create, delete


SPECS: dict[str, Spec] = {
    'constituency': Spec('constituency', {
        'acNumber': 'ac_number', 'district': 'district_en', 'lokSabha': 'lok_sabha', 'state': 'state',
        'reservation': 'reservation', 'mlaName': 'mla_name', 'officePhone': 'office_phone',
        'officeAddress': 'office_address'}, local='name', ints=('acNumber',), create=False, delete=False),
    'geography': Spec('geo_node', {
        'level': 'level_code', 'parentId': 'parent_code', 'lgdCode': 'lgd_code', 'censusCode': 'census_code',
        'ecCode': 'ec_code', 'voterCount': 'voter_count', 'latitude': 'latitude', 'longitude': 'longitude'},
        local='name', required=('level',), ints=('voterCount',)),
    'department': Spec('department', {'headName': 'head_name', 'phone': 'phone', 'email': 'email'}, local='name'),
    'priority': Spec('priority', {'level': 'level', 'slaHours': 'sla_hours'}, local='name',
                     required=('level', 'slaHours'), ints=('level', 'slaHours')),
    'category': Spec('complaint_category', {
        'departmentId': 'default_department', 'priorityId': 'default_priority', 'keywords': 'keywords'},
        local='name', required=('departmentId', 'priorityId')),
    'role': Spec('role', {'name': 'name_en'}, required=('name',)),
    'user': Spec('app_user', {'name': 'full_name', 'email': 'email', 'mobile': 'mobile', 'roleId': 'role_code',
                              'departmentId': 'department_code', 'geoScope': 'geo_scope'}, required=('name', 'email', 'roleId')),
    'cadre': Spec('cadre', {'name': 'full_name', 'designation': 'designation', 'zpGroupId': 'zp_group',
                            'psGanId': 'ps_gan', 'gpId': 'gp', 'boothId': 'booth', 'mobile': 'mobile',
                            'joinedOn': 'joined_on'}, required=('name', 'designation')),
    # The rule types are what the alert job knows how to run: thresholds are edited, rules are not added
    'alertRule': Spec('alert_rule', {'name': 'name_en', 'windowDays': 'window_days', 'thresholdPct': 'threshold_pct',
                                     'minCount': 'min_count', 'staleDays': 'stale_days', 'severity': 'severity'},
                      ints=('windowDays', 'thresholdPct', 'minCount', 'staleDays'), create=False, delete=False),
}


def _spec(key: str) -> Spec:
    if key not in LOADERS:
        raise not_found(f'Unknown master "{key}"')
    spec = SPECS.get(key)
    if spec is None:
        raise ApiProblem(405, 'READ_ONLY', f'{key.capitalize()} is managed by the system and cannot be edited here.')
    return spec


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _values(spec: Spec, data: dict, creating: bool) -> dict[str, Any]:
    """Table column -> value for the fields present in `data`."""
    out: dict[str, Any] = {}
    for field, column in spec.columns.items():
        if field not in data:
            continue
        value = _clean(data[field])
        if field in _MASKED_FIELDS and isinstance(value, str) and '*' in value:
            continue  # the screen showed a masked number: keep the stored one
        if field in spec.ints and value is not None:
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise invalid(f'{field} must be a whole number', [{'field': field, 'message': 'Not a number'}])
        out[column] = value
    if spec.local and spec.local in data:
        name = data[spec.local] or {}
        if isinstance(name, str):
            name = {'en': name}
        for loc in ('en', 'hi', 'mr'):
            if loc in name:
                out[f'name_{loc}'] = _clean(name[loc])
    if 'active' in data:
        active = data['active']
        out['active'] = active if isinstance(active, bool) else (
            str(active).strip().lower() in ('true', '1', 'yes', 'y', 'active'))
    missing = [f for f in spec.required if creating and _clean(data.get(f)) is None]
    if spec.local and creating and not out.get('name_en'):
        missing.append('name.en')
    if missing:
        raise invalid(f'Required: {", ".join(missing)}', [{'field': f, 'message': 'Required'} for f in missing])
    if spec.local and 'name_en' in out and not out['name_en']:
        raise invalid('English name is required', [{'field': 'name.en', 'message': 'Required'}])
    return out


def _check_geo_parent(parent: str | None, code: str | None, level: str | None) -> None:
    parent = _clean(parent)
    if parent is None:
        return
    if parent == code:
        raise ApiProblem(422, 'INVALID_PARENT', 'A place cannot be its own parent')
    row = query('SELECT level_code FROM dbo.geo_node WHERE code = ?', parent)
    if not row:
        raise ApiProblem(422, 'INVALID_REFERENCE', f'Unknown parent "{parent}"')
    allowed = query('SELECT 1 AS ok FROM dbo.geo_level_child WHERE parent_level = ? AND child_level = ?',
                    row[0]['level_code'], level)
    if not allowed:
        raise ApiProblem(422, 'INVALID_PARENT', f'A {level} cannot be placed under a {row[0]["level_code"]}')


# Which thresholds each rule type uses, and their limits (the same as ck_alert_rule_numbers)
_ALERT_FIELDS = {
    'RISING_COUNT': ('window_days', 'threshold_pct', 'min_count'),
    'SLA_BREACH': (),
    'STALE_STATUS': ('stale_days',),
}
_ALERT_LIMITS = {'window_days': ('Days compared', 1, 90), 'threshold_pct': ('% rise', 1, 1000),
                 'min_count': ('Minimum complaints', 1, 1000), 'stale_days': ('Days without an update', 1, 90)}
_ALERT_API_NAMES = {'window_days': 'windowDays', 'threshold_pct': 'thresholdPct', 'min_count': 'minCount',
                    'stale_days': 'staleDays'}


def _check_alert_rule(code: str, values: dict) -> None:
    rule_type = query('SELECT rule_type AS t FROM dbo.alert_rule WHERE code = ?', code)[0]['t']
    wanted = _ALERT_FIELDS[rule_type]
    for column, (label, lo, hi) in _ALERT_LIMITS.items():
        if column not in values:
            continue
        if column not in wanted:
            values.pop(column)  # e.g. a % rise on the SLA rule: not used, not stored
            continue
        if values[column] is None or not lo <= values[column] <= hi:
            raise invalid(f'{label} must be between {lo} and {hi}',
                          [{'field': _ALERT_API_NAMES[column], 'message': f'{lo} to {hi}'}])
    if 'severity' in values and values['severity'] not in ('critical', 'warning', 'info'):
        raise invalid('Severity must be critical, warning or info', [{'field': 'severity', 'message': 'Invalid'}])


def _check_coordinates(values: dict) -> None:
    """Latitude and longitude come together, as decimal degrees inside India (for the ward map)."""
    for column, lo, hi in (('latitude', 6.0, 37.5), ('longitude', 68.0, 97.5)):
        if values.get(column) is None:
            continue
        try:
            values[column] = round(float(values[column]), 6)
        except (TypeError, ValueError):
            raise invalid(f'{column.capitalize()} must be a number like 19.5712', [{'field': column, 'message': 'Not a number'}])
        if not lo <= values[column] <= hi:
            raise invalid(f'{column.capitalize()} must be between {lo} and {hi} (India)',
                          [{'field': column, 'message': 'Outside India'}])
    if ('latitude' in values) != ('longitude' in values) or (values.get('latitude') is None) != (values.get('longitude') is None):
        raise invalid('Enter both latitude and longitude, or neither', [{'field': 'latitude', 'message': 'Both needed'}])


def _save(key: str, data: dict, record_id: str | None) -> str:
    """Insert (record_id None) or update one record; returns its code."""
    spec = _spec(key)
    creating = record_id is None
    if creating and not spec.can_create:
        raise ApiProblem(405, 'NOT_ALLOWED', f'{key.capitalize()} has exactly one record: edit it instead.')
    values = _values(spec, data, creating)
    if creating:
        code = _clean(data.get('code'))
        if not code:
            raise invalid('Code is required', [{'field': 'code', 'message': 'Required'}])
        code = code.upper()
        if query(f'SELECT 1 AS ok FROM dbo.{spec.table} WHERE code = ?', code):
            raise ApiProblem(409, 'DUPLICATE_CODE', f'Code "{code}" already exists')
    else:
        code = record_id
        current = query(f'SELECT * FROM dbo.{spec.table} WHERE code = ?', code)
        if not current:
            raise not_found(f'{key} "{code}" not found')
    if key == 'geography':
        level = values.get('level_code') or (None if creating else current[0]['level_code'])
        if not creating and 'level_code' in values and values['level_code'] != current[0]['level_code']:
            raise invalid('The level of a place cannot be changed')
        if 'parentId' in data:
            _check_geo_parent(data.get('parentId'), code, level)
    if key == 'alertRule':
        _check_alert_rule(code, values)
    if key == 'geography':
        _check_coordinates(values)

    try:
        with transaction() as cur:
            if creating:
                cols = ['code', *values]
                marks = ', '.join('?' * len(cols))
                cur.execute(f'INSERT INTO dbo.{spec.table} ({", ".join(cols)}) VALUES ({marks})',
                            code, *values.values())
            elif values:
                sets = ', '.join(f'{c} = ?' for c in values)
                cur.execute(f'UPDATE dbo.{spec.table} SET {sets}, updated_at = SYSUTCDATETIME() WHERE code = ?',
                            *values.values(), code)
            if key == 'role' and 'permissions' in data:
                perms = data['permissions'] or []
                if isinstance(perms, str):
                    perms = [p.strip() for p in perms.replace(';', ',').split(',') if p.strip()]
                cur.execute('DELETE FROM dbo.role_permission WHERE role_code = ?', code)
                for perm in dict.fromkeys(perms):
                    cur.execute('INSERT INTO dbo.role_permission (role_code, permission_code) VALUES (?, ?)',
                                code, perm)
    except pyodbc.Error as error:
        number = sql_error_number(error)
        if number == 547:
            raise ApiProblem(422, 'INVALID_REFERENCE', 'A value points to a record that does not exist '
                             '(check the codes for office, role, priority, parent or permissions).') from error
        if number in (2601, 2627):
            raise ApiProblem(409, 'DUPLICATE', 'Another record already uses one of these values '
                             '(for users: the e-mail address).') from error
        if number in (8152, 2628):
            raise invalid('A value is too long') from error
        raise
    return code


def _one(key: str, code: str) -> dict:
    for row in _load(key):
        if row['id'] == code:
            return row
    raise not_found(f'{key} "{code}" not found')


class ImportBody(BaseModel):
    rows: list[dict]


class MoveBody(BaseModel):
    parentId: str


@router.post('/geography/{node_id}/move')
def geo_move(node_id: str, body: MoveBody, request: Request, user: CurrentUser = Depends(current_user)) -> dict:
    _check_write('geography', user, request)
    node = _one('geography', node_id)
    _check_geo_parent(body.parentId, node_id, node['level'])
    # A place cannot move under one of its own sub-areas
    ancestors = {p['id'] for p in _path({r['id']: r for r in _load('geography')}, body.parentId)}
    if node_id in ancestors:
        raise ApiProblem(422, 'INVALID_PARENT', 'A place cannot move under one of its own sub-areas')
    with transaction() as cur:
        cur.execute('UPDATE dbo.geo_node SET parent_code = ?, updated_at = SYSUTCDATETIME() WHERE code = ?',
                    body.parentId, node_id)
    return _one('geography', node_id)


@router.post('/{key}/import')
def import_master(key: str, body: ImportBody, request: Request, user: CurrentUser = Depends(current_user)) -> dict:
    _spec(key)
    _check_write(key, user, request)
    existing = {r['id'] for r in _load(key)}
    result: dict[str, Any] = {'created': 0, 'updated': 0, 'failed': []}
    for row in body.rows:
        line, data = row.get('line'), row.get('data') or {}
        code = (_clean(data.get('code')) or '').upper()
        try:
            if code in existing:
                _save(key, data, code)
                result['updated'] += 1
            else:
                existing.add(_save(key, data, None))
                result['created'] += 1
        except (ApiProblem, HTTPException) as error:
            reason = error.message if isinstance(error, ApiProblem) else str(error.detail)
            result['failed'].append({'line': line, 'reason': reason})
    audit('IMPORT', key, f'{result["created"]} created, {result["updated"]} updated', user.code, request)
    return result


@router.post('/{key}', status_code=201)
def create_master(key: str, data: dict, request: Request, user: CurrentUser = Depends(current_user)) -> dict:
    _check_write(key, user, request)
    code = _save(key, data, None)
    audit('INSERT', key, code, user.code, request)
    return _masked([_one(key, code)], user)[0]


@router.put('/{key}/{record_id}')
def update_master(key: str, record_id: str, data: dict, request: Request,
                  user: CurrentUser = Depends(current_user)) -> dict:
    _check_write(key, user, request)
    data = {k: v for k, v in data.items() if k not in ('id', 'code', 'usageCount', 'updatedAt')}
    if key == 'user' and record_id == user.code and data.get('roleId') not in (None, user.role):
        raise ApiProblem(422, 'VALIDATION', 'You cannot change your own role. Ask another administrator.')
    _save(key, data, record_id)
    if key == 'user' and 'roleId' in data:
        end_all_sessions(record_id)  # new permissions apply from the next sign-in
    audit('UPDATE', key, record_id, user.code, request, ', '.join(sorted(data))[:500])
    return _masked([_one(key, record_id)], user)[0]


def _set_active(key: str, record_id: str, active: bool, request: Request, user: CurrentUser) -> dict:
    spec = _spec(key)
    _check_write(key, user, request)
    if key == 'user' and record_id == user.code and not active:
        raise ApiProblem(422, 'VALIDATION', 'You cannot deactivate your own account.')
    _one(key, record_id)
    with transaction() as cur:
        cur.execute(f'UPDATE dbo.{spec.table} SET active = ?, updated_at = SYSUTCDATETIME() WHERE code = ?',
                    active, record_id)
        if key == 'user' and not active:
            end_all_sessions(record_id, cur=cur)  # signed out everywhere at once
    audit('UPDATE', key, record_id, user.code, request, 'activated' if active else 'deactivated')
    return _masked([_one(key, record_id)], user)[0]


@router.post('/{key}/{record_id}/activate')
def activate(key: str, record_id: str, request: Request, user: CurrentUser = Depends(current_user)) -> dict:
    return _set_active(key, record_id, True, request, user)


@router.post('/{key}/{record_id}/deactivate')
def deactivate(key: str, record_id: str, request: Request, user: CurrentUser = Depends(current_user)) -> dict:
    return _set_active(key, record_id, False, request, user)


@router.delete('/{key}/{record_id}', status_code=204)
def delete_master(key: str, record_id: str, request: Request, user: CurrentUser = Depends(current_user)) -> None:
    spec = _spec(key)
    _check_write(key, user, request)
    if key == 'user' and record_id == user.code:
        raise ApiProblem(422, 'VALIDATION', 'You cannot delete your own account.')
    if not spec.can_delete:
        raise ApiProblem(405, 'NOT_ALLOWED', f'{key.capitalize()} cannot be deleted.')
    usage = _one(key, record_id)['usageCount']
    if usage:
        plural = '' if usage == 1 else 's'
        raise ApiProblem(409, 'IN_USE', f'Used by {usage} other record{plural}; deactivate it instead.')
    try:
        with transaction() as cur:
            if key == 'role':
                cur.execute('DELETE FROM dbo.role_permission WHERE role_code = ?', record_id)
            if key == 'user':
                cur.execute('DELETE FROM dbo.auth_session WHERE user_code = ?', record_id)
            cur.execute(f'DELETE FROM dbo.{spec.table} WHERE code = ?', record_id)
    except pyodbc.Error as error:
        if sql_error_number(error) == 547:
            raise ApiProblem(409, 'IN_USE', 'Other records still point to it; deactivate it instead.') from error
        raise
    audit('DELETE', key, record_id, user.code, request)
