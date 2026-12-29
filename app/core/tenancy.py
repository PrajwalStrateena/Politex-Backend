"""
Offices (tenants): one installation serves many politicians' offices, each with its own data.

- Isolation: every office has its own SQL Server database (same schema), its own folder for attachments and
  PDFs, and its own key for citizen contact details. Nothing is shared between offices, so one office's staff,
  sessions, complaints or voter data can never appear in another's, even through a bug in a query.
- The catalog database (CATALOG_DB, db/catalog/) lists the offices: code, name, database, web addresses and
  status. A suspended office's addresses answer 403 (subscription lapsed) without touching its data.
- Which office a request is for comes from its web address (resolve_host): a hostname listed for the office,
  else <code>.<TENANT_BASE_DOMAIN>, else DEFAULT_TENANT. Development can choose with the X-Politex-Tenant header
  when ALLOW_TENANT_HEADER=true.
- The current office is a context variable, set by TenantMiddleware for each request and by use_tenant() for
  the command line and the scheduled jobs. app.core.db connects to its database; nothing else needs to know.
- Without CATALOG_DB the installation is one office (DB_NAME, STORAGE paths and PII_KEY as before).
"""

import json
import logging
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

import anyio
import pyodbc

from app.core.config import get_settings

log = logging.getLogger('politex.tenancy')

CODE_PATTERN = re.compile(r'^[A-Z][A-Z0-9_]{1,30}$')
STATUSES = ('ACTIVE', 'SUSPENDED', 'ARCHIVED')
SINGLE = 'DEFAULT'
_CACHE_SECONDS = 30


class UnknownTenant(Exception):
    """No office is served at this address, or no office was chosen."""


@dataclass(frozen=True)
class Tenant:
    code: str
    name: str
    db_name: str
    hostnames: tuple[str, ...] = ()
    status: str = 'ACTIVE'
    storage_dir: str | None = None     # None: <TENANT_STORAGE_ROOT>/<code>
    pii_key_file: str | None = None    # None: <TENANT_SECRETS_ROOT>/<code>/pii.key
    single: bool = False               # the one office of an installation without a catalog

    @property
    def active(self) -> bool:
        return self.status == 'ACTIVE'

    def _storage(self) -> Path:
        return Path(self.storage_dir or Path(get_settings().tenant_storage_root) / self.code)

    @property
    def attachments_dir(self) -> Path:
        return Path(get_settings().attachments_dir) if self.single else self._storage() / 'attachments'

    @property
    def documents_dir(self) -> Path:
        return Path(get_settings().documents_dir) if self.single else self._storage() / 'documents'

    @property
    def key_file(self) -> Path:
        if self.single:
            return Path(get_settings().pii_key_file)
        return Path(self.pii_key_file or Path(get_settings().tenant_secrets_root) / self.code / 'pii.key')

    @property
    def key_value(self) -> str:
        """PII_KEY from .env applies only to the single office; offices of a catalog use key files."""
        return get_settings().pii_key if self.single else ''


def single_tenant() -> Tenant:
    return Tenant(SINGLE, 'Politex', get_settings().db_name, single=True)


# ------------------------------------------------------------------ the catalog

_lock = threading.Lock()
_cache: tuple[float, dict[str, Tenant]] | None = None


def catalog_connection() -> pyodbc.Connection:
    settings = get_settings()
    return pyodbc.connect(settings.connection_string(settings.catalog_db), timeout=5, autocommit=True)


def _load_catalog() -> dict[str, Tenant]:
    conn = catalog_connection()
    try:
        rows = conn.cursor().execute(
            """SELECT code, display_name, db_name, hostnames, status, storage_dir, pii_key_file
               FROM dbo.tenant""").fetchall()
    finally:
        conn.close()
    return {r.code: Tenant(r.code, r.display_name, r.db_name,
                           tuple(h.strip().lower() for h in (r.hostnames or '').split(',') if h.strip()),
                           r.status, r.storage_dir, r.pii_key_file) for r in rows}


def tenants(refresh: bool = False) -> dict[str, Tenant]:
    """Every office in the catalog by code (cached for 30 seconds), or the single office."""
    global _cache
    if not get_settings().multi_tenant:
        t = single_tenant()
        return {t.code: t}
    with _lock:
        if refresh or _cache is None or time.monotonic() - _cache[0] > _CACHE_SECONDS:
            _cache = (time.monotonic(), _load_catalog())
        return _cache[1]


def forget_catalog() -> None:
    global _cache
    with _lock:
        _cache = None


def active_tenants() -> list[Tenant]:
    return [t for t in tenants().values() if t.active]


def get_tenant(code: str) -> Tenant:
    found = tenants().get(code.strip().upper())
    if found is None:
        found = tenants(refresh=True).get(code.strip().upper())
    if found is None:
        raise UnknownTenant(f'No office with the code {code}.')
    return found


def resolve_host(host: str | None, header: str | None = None) -> Tenant | None:
    """The office served at this web address (Host header, port removed), or None."""
    settings = get_settings()
    if not settings.multi_tenant:
        return single_tenant()
    if header and settings.allow_tenant_header:
        return tenants().get(header.strip().upper())
    host = (host or '').split(':')[0].strip().lower().rstrip('.')
    offices = tenants()
    for t in offices.values():
        if host in t.hostnames:
            return t
    base = settings.tenant_base_domain.strip().lower().lstrip('.')
    if base and host.endswith('.' + base):
        label = host[:-len(base) - 1]
        if '.' not in label and label.upper() in offices:
            return offices[label.upper()]
    if settings.default_tenant:
        return offices.get(settings.default_tenant.strip().upper())
    return None


# ------------------------------------------------------------------ the current office

_current: ContextVar[Tenant | None] = ContextVar('politex_tenant', default=None)


def current_tenant() -> Tenant:
    """The office this request, job or command works for. Never a guess: without one, an error."""
    tenant = _current.get()
    if tenant is not None:
        return tenant
    if not get_settings().multi_tenant:
        return single_tenant()
    raise UnknownTenant('No office chosen for this work.')


def current_code() -> str:
    return current_tenant().code


@contextmanager
def use_tenant(tenant: Tenant | str) -> Iterator[Tenant]:
    """Work for this office until the block ends (command line, scheduled jobs, tests)."""
    if isinstance(tenant, str):
        tenant = get_tenant(tenant)
    token = _current.set(tenant)
    try:
        yield tenant
    finally:
        _current.reset(token)


def for_each_tenant(job, label: str) -> None:
    """Run job() once for every active office; one office's failure does not stop the others."""
    try:
        offices = active_tenants()
    except Exception:
        log.exception('%s: could not read the list of offices', label)
        return
    for tenant in offices:
        with use_tenant(tenant):
            try:
                job()
            except Exception:
                log.exception('%s: failed for office %s', label, tenant.code)


# ------------------------------------------------------------------ requests

# Paths that answer without an office (load balancer checks, API docs)
_NO_TENANT = ('/api/health', '/api/docs', '/api/openapi.json', '/api/docs/oauth2-redirect')


class TenantMiddleware:
    """Sets the current office for each request from its web address; unknown or suspended offices are refused
    before any route runs."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not get_settings().multi_tenant:
            return await self.app(scope, receive, send)
        headers = {k.decode('latin-1').lower(): v.decode('latin-1') for k, v in scope.get('headers', [])}
        try:
            tenant = await anyio.to_thread.run_sync(resolve_host, headers.get('host'),
                                                     headers.get('x-politex-tenant'))
        except pyodbc.Error:
            log.exception('catalog database unavailable')
            return await _refuse(send, 503, 'DB_UNAVAILABLE', 'Cannot reach the database. Try again shortly.')
        if tenant is None:
            if scope['path'] in _NO_TENANT:
                return await self.app(scope, receive, send)
            return await _refuse(send, 404, 'UNKNOWN_OFFICE', 'No office is set up at this address.')
        if not tenant.active and scope['path'] not in _NO_TENANT:
            return await _refuse(send, 403, 'OFFICE_SUSPENDED',
                                 'This office account is suspended. Contact Politex support.')
        token = _current.set(tenant)
        try:
            await self.app(scope, receive, send)
        finally:
            _current.reset(token)


async def _refuse(send, status: int, code: str, message: str) -> None:
    body = json.dumps({'message': message, 'code': code, 'detail': message}).encode()
    await send({'type': 'http.response.start', 'status': status,
                'headers': [(b'content-type', b'application/json'), (b'content-length', str(len(body)).encode()),
                            (b'cache-control', b'no-store')]})
    await send({'type': 'http.response.body', 'body': body})
