"""
Setting up offices (tenants): the catalog, a database per office, and migrations for all of them.

- create_tenant: a new database built from db/politex_schema_and_seed.sql and every script of db/migrations,
  emptied of the sample constituency's data (db/tenant/blank_constituency.sql), given the office's constituency
  profile, its folders and its own encryption key, and listed in the catalog. The office then loads its own
  places and results (app/services/data_pack.py) and its family list and voter roll from the app.
- migrate: brings a database up to date; dbo.schema_migration records what it has had. Run it for every office
  after deploying a new version (python -m app.cli tenant migrate --all).
- register_existing: lists a database made before the catalog (the first office's Politex database) as an office,
  keeping its files and key where they are.

Scripts are run through pyodbc (no sqlcmd needed): batches split at GO lines, UTF-8 text, QUOTED_IDENTIFIER on.
"""

import base64
import logging
import os
import re
from pathlib import Path

import pyodbc

from app.core import tenancy
from app.core.config import get_settings

log = logging.getLogger('politex.provisioning')

DB_DIR = Path(__file__).resolve().parents[2] / 'db'
BASE_SCRIPT = DB_DIR / 'politex_schema_and_seed.sql'
MIGRATIONS_DIR = DB_DIR / 'migrations'
CATALOG_SCRIPTS = sorted((DB_DIR / 'catalog').glob('*.sql'))
BLANK_SCRIPT = DB_DIR / 'tenant' / 'blank_constituency.sql'
BASE_NAME = '000_base'
_GO = re.compile(r'^\s*GO\s*(--.*)?$', re.IGNORECASE | re.MULTILINE)
_DB_NAME = re.compile(r'^[A-Za-z][A-Za-z0-9_]{0,99}$')


class ProvisioningError(Exception):
    pass


# ------------------------------------------------------------------ running scripts

def connect_to(database: str) -> pyodbc.Connection:
    conn = pyodbc.connect(get_settings().connection_string(database), timeout=10, autocommit=True)
    conn.timeout = 600  # generated scripts (village outlines) take a while
    return conn


def run_script(conn: pyodbc.Connection, path: Path) -> None:
    """Every batch of a .sql file, in order; stops at the first error."""
    text = path.read_text(encoding='utf-8-sig')
    cur = conn.cursor()
    for number, batch in enumerate(_split(text), start=1):
        try:
            cur.execute(batch)
            while cur.nextset():  # errors after the first statement surface here
                pass
        except pyodbc.Error as error:
            raise ProvisioningError(f'{path.name}, batch {number}: {error}') from error


def _split(text: str) -> list[str]:
    parts = _GO.split(text)
    # re.split with a group returns the comments too: keep only the SQL between GO lines
    out = [p for i, p in enumerate(parts) if i % 2 == 0]
    return [p.strip() for p in out if p and _has_sql(p)]


def _has_sql(batch: str) -> bool:
    without = re.sub(r'/\*.*?\*/', '', batch, flags=re.S)
    without = re.sub(r'--[^\n]*', '', without)
    return bool(without.strip())


def _check_db_name(name: str) -> str:
    if not _DB_NAME.match(name):
        raise ProvisioningError(f'Database name {name!r}: use letters, digits and _ only, starting with a letter.')
    return name


def database_exists(name: str) -> bool:
    conn = connect_to('master')
    try:
        return conn.cursor().execute('SELECT DB_ID(?)', name).fetchone()[0] is not None
    finally:
        conn.close()


def create_database(name: str) -> None:
    _check_db_name(name)
    if database_exists(name):
        raise ProvisioningError(f'The database {name} already exists.')
    collation = get_settings().tenant_db_collation
    if not re.match(r'^[A-Za-z0-9_]+$', collation):
        raise ProvisioningError('TENANT_DB_COLLATION is not a collation name.')
    conn = connect_to('master')
    try:
        conn.cursor().execute(f'CREATE DATABASE [{name}] COLLATE {collation}')
    finally:
        conn.close()


# ------------------------------------------------------------------ migrations

def migration_files() -> list[Path]:
    return sorted(p for p in MIGRATIONS_DIR.glob('*.sql') if re.match(r'^\d{3}_', p.name))


def _number(path_or_name: str | Path) -> int:
    return int(Path(path_or_name).name[:3])


def migrate(database: str) -> list[str]:
    """Runs the base script on an empty database, then every migration it has not had. Returns what ran."""
    conn = connect_to(database)
    ran: list[str] = []
    try:
        cur = conn.cursor()
        if cur.execute("SELECT OBJECT_ID('dbo.app_setting')").fetchone()[0] is None:
            run_script(conn, BASE_SCRIPT)
            ran.append(BASE_NAME)
        cur.execute("""IF OBJECT_ID('dbo.schema_migration') IS NULL
                         CREATE TABLE dbo.schema_migration (name VARCHAR(100) NOT NULL PRIMARY KEY,
                                                            applied_at DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME())""")
        done = {r.name for r in cur.execute('SELECT name FROM dbo.schema_migration').fetchall()}
        if not done:
            # A database from before the table: its schema_version says which scripts it has had (2.22.0: 022)
            row = cur.execute("SELECT setting_value FROM dbo.app_setting WHERE setting_key = 'schema_version'").fetchone()
            minor = int(row[0].split('.')[1]) if row and re.match(r'^\d+\.\d+', row[0] or '') else 0
            baseline = [BASE_NAME] + [p.name for p in migration_files() if _number(p) <= minor]
            cur.executemany('INSERT INTO dbo.schema_migration (name) VALUES (?)', [(n,) for n in baseline])
            done = set(baseline)
        for path in migration_files():
            if path.name in done:
                continue
            log.info('%s: running %s', database, path.name)
            run_script(conn, path)
            cur.execute('INSERT INTO dbo.schema_migration (name) VALUES (?)', path.name)
            ran.append(path.name)
        return ran
    finally:
        conn.close()


def pending(database: str) -> list[str]:
    conn = connect_to(database)
    try:
        cur = conn.cursor()
        if cur.execute("SELECT OBJECT_ID('dbo.schema_migration')").fetchone()[0] is None:
            return ['(not tracked yet: run migrate)']
        done = {r.name for r in cur.execute('SELECT name FROM dbo.schema_migration').fetchall()}
        return [p.name for p in migration_files() if p.name not in done]
    finally:
        conn.close()


# ------------------------------------------------------------------ the catalog

def init_catalog() -> str:
    """Creates the catalog database (CATALOG_DB) if needed and its tables."""
    name = get_settings().catalog_db.strip()
    if not name:
        raise ProvisioningError('Set CATALOG_DB in .env first (for example CATALOG_DB=PolitexCatalog).')
    _check_db_name(name)
    if not database_exists(name):
        conn = connect_to('master')
        try:
            conn.cursor().execute(f'CREATE DATABASE [{name}]')
        finally:
            conn.close()
    conn = connect_to(name)
    try:
        for script in CATALOG_SCRIPTS:
            run_script(conn, script)
    finally:
        conn.close()
    return name


def _catalog() -> pyodbc.Connection:
    if not get_settings().multi_tenant:
        raise ProvisioningError('Set CATALOG_DB in .env and run `python -m app.cli tenant init-catalog` first.')
    return tenancy.catalog_connection()


def log_action(code: str, action: str, detail: str | None = None) -> None:
    conn = _catalog()
    try:
        conn.cursor().execute('INSERT INTO dbo.tenant_log (tenant_code, action, detail) VALUES (?, ?, ?)',
                              code, action, (detail or '')[:2000] or None)
    finally:
        conn.close()


def check_code(code: str) -> str:
    code = code.strip().upper()
    if not tenancy.CODE_PATTERN.match(code):
        raise ProvisioningError('Office code: 2-31 capital letters, digits or _, starting with a letter '
                                '(e.g. SANGAMNER, KOPARGAON_MLA).')
    return code


def _insert_tenant(code: str, name: str, db_name: str, hostnames: list[str], storage_dir: str | None = None,
                   pii_key_file: str | None = None, contact: dict | None = None) -> None:
    contact = contact or {}
    conn = _catalog()
    try:
        cur = conn.cursor()
        if cur.execute('SELECT 1 FROM dbo.tenant WHERE code = ? OR db_name = ?', code, db_name).fetchone():
            raise ProvisioningError(f'An office with the code {code} or the database {db_name} is already listed.')
        cur.execute("""INSERT INTO dbo.tenant (code, display_name, db_name, hostnames, storage_dir, pii_key_file,
                                               plan_name, contact_name, contact_email, contact_phone)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    code, name, db_name, ','.join(h.strip().lower() for h in hostnames if h.strip()) or None,
                    storage_dir, pii_key_file, contact.get('plan'), contact.get('name'), contact.get('email'),
                    contact.get('phone'))
    finally:
        conn.close()
    tenancy.forget_catalog()


def set_status(code: str, status: str, note: str | None = None) -> None:
    status = status.upper()
    if status not in tenancy.STATUSES:
        raise ProvisioningError(f'Status must be one of {", ".join(tenancy.STATUSES)}.')
    conn = _catalog()
    try:
        changed = conn.cursor().execute(
            'UPDATE dbo.tenant SET status = ?, updated_at = SYSUTCDATETIME() WHERE code = ?', status, code).rowcount
    finally:
        conn.close()
    if not changed:
        raise ProvisioningError(f'No office {code}.')
    tenancy.forget_catalog()
    log_action(code, status, note)


def set_hostnames(code: str, hostnames: list[str]) -> None:
    conn = _catalog()
    try:
        changed = conn.cursor().execute(
            'UPDATE dbo.tenant SET hostnames = ?, updated_at = SYSUTCDATETIME() WHERE code = ?',
            ','.join(h.strip().lower() for h in hostnames if h.strip()) or None, code).rowcount
    finally:
        conn.close()
    if not changed:
        raise ProvisioningError(f'No office {code}.')
    tenancy.forget_catalog()
    log_action(code, 'HOSTNAMES', ','.join(hostnames))


def list_tenants() -> list[dict]:
    conn = _catalog()
    try:
        cur = conn.cursor()
        cur.execute("""SELECT code, display_name, db_name, hostnames, status, plan_name, paid_until, created_at
                       FROM dbo.tenant ORDER BY code""")
        columns = [c[0] for c in cur.description]
        return [dict(zip(columns, r)) for r in cur.fetchall()]
    finally:
        conn.close()


# ------------------------------------------------------------------ an office's own folders and key

def prepare_files(tenant: tenancy.Tenant) -> Path:
    """The office's folders and encryption key (a new random key if it has none). Returns the key file."""
    tenant.attachments_dir.mkdir(parents=True, exist_ok=True)
    tenant.documents_dir.mkdir(parents=True, exist_ok=True)
    key_file = tenant.key_file
    if not key_file.exists():
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_text(base64.b64encode(os.urandom(32)).decode())
    return key_file


# ------------------------------------------------------------------ a new office

def create_tenant(code: str, display_name: str, profile: dict, hostnames: list[str] | None = None,
                  db_name: str | None = None, contact: dict | None = None) -> tenancy.Tenant:
    """A new, empty office for one assembly constituency. profile: acNumber, name, nameMr, nameHi, district,
    districtMr, state, lokSabha, reservation, mlaName (acNumber, name, district and state required)."""
    code = check_code(code)
    for field in ('acNumber', 'name', 'district', 'state'):
        if not profile.get(field):
            raise ProvisioningError(f'The constituency profile needs {field}.')
    db_name = _check_db_name(db_name or f'Politex_{code}')
    if code in tenancy.tenants(refresh=True):
        raise ProvisioningError(f'The office {code} already exists.')

    create_database(db_name)
    try:
        ran = migrate(db_name)
        conn = connect_to(db_name)
        try:
            run_script(conn, BLANK_SCRIPT)
            _insert_profile(conn.cursor(), profile)
        finally:
            conn.close()
    except Exception:
        log.exception('creating %s failed; the database %s is left for inspection', code, db_name)
        raise
    _insert_tenant(code, display_name, db_name, hostnames or [], contact=contact)
    tenant = tenancy.get_tenant(code)
    prepare_files(tenant)
    log_action(code, 'CREATED', f'database {db_name}; scripts: {", ".join(ran)}')
    return tenant


def _insert_profile(cur: pyodbc.Cursor, p: dict) -> None:
    """The constituency row and the top of the office's geography (the constituency itself)."""
    ac = int(p['acNumber'])
    code = f'AC-{ac}'
    cur.execute("""INSERT INTO dbo.constituency (code, ac_number, name_en, name_hi, name_mr, district_en, district_mr,
                                                 lok_sabha, state, reservation, mla_name)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                code, ac, p['name'], p.get('nameHi'), p.get('nameMr'), p['district'], p.get('districtMr'),
                p.get('lokSabha'), p['state'], p.get('reservation'), p.get('mlaName'))
    cur.execute("""INSERT INTO dbo.geo_node (code, level_code, parent_code, name_en, name_mr, name_hi)
                   VALUES (?, 'constituency', NULL, ?, ?, ?)""",
                code, f"{ac} – {p['name']} Assembly Constituency",
                f"{ac} – {p['nameMr']} विधानसभा मतदारसंघ" if p.get('nameMr') else None,
                f"{ac} – {p['nameHi']} विधानसभा क्षेत्र" if p.get('nameHi') else None)
    cur.execute("UPDATE dbo.app_setting SET setting_value = ? WHERE setting_key = 'constituency_code'", code)


def register_existing(code: str, display_name: str, db_name: str, hostnames: list[str] | None = None,
                      storage_dir: str | None = None, pii_key_file: str | None = None) -> tenancy.Tenant:
    """Lists a database that already holds an office's data (the first office's Politex database), keeping its
    files and key where they are, and brings it up to date."""
    code = check_code(code)
    _check_db_name(db_name)
    if not database_exists(db_name):
        raise ProvisioningError(f'No database {db_name}.')
    if pii_key_file and not Path(pii_key_file).exists():
        raise ProvisioningError(f'No key file at {pii_key_file}: without the office\'s own key its numbers '
                                'cannot be read.')
    ran = migrate(db_name)
    _insert_tenant(code, display_name, db_name, hostnames or [], storage_dir, pii_key_file)
    tenant = tenancy.get_tenant(code)
    prepare_files(tenant)
    log_action(code, 'REGISTERED', f'existing database {db_name}; scripts: {", ".join(ran) or "none"}')
    return tenant


def migrate_tenant(tenant: tenancy.Tenant) -> list[str]:
    ran = migrate(tenant.db_name)
    if ran and get_settings().multi_tenant:
        log_action(tenant.code, 'MIGRATED', ', '.join(ran))
    return ran
