"""
Sign-in, sessions and permissions.

- Passwords: scrypt (Python standard library), random 16-byte salt, stored as
  "scrypt$N$r$p$salt$hash". Never logged, never returned.
- Sessions: a random token in an httpOnly, SameSite=Strict cookie (or an
  "Authorization: Bearer" header for scripts). The database stores only the
  token's SHA-256, so a stolen database copy cannot be used to sign in.
  Sessions end after `session_hours`, or after `session_idle_minutes` unused.
- Lockout: `login_max_failures` wrong passwords lock the account for
  `login_lockout_minutes`.
- Permissions come from the user's role (dbo.role_permission). Routes declare
  what they need with `Depends(require('grievances.view'))`.
"""

import base64
import hashlib
import json
import hmac
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from fastapi import Depends, Request

from app.core.config import get_settings
from app.core.db import query, query_one, transaction
from app.core.errors import ApiProblem

COOKIE = 'politex_session'
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 1
MIN_PASSWORD = 10


# ------------------------------------------------------------------ passwords

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=64)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f'scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${b64(salt)}${b64(digest)}'


def verify_password(password: str, stored: str | None) -> bool:
    if not stored or not stored.startswith('scrypt$'):
        # Same work as a real check, so an unknown e-mail takes as long as a wrong password
        hashlib.scrypt(password.encode(), salt=b'0' * 16, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=64)
        return False
    _, n, r, p, salt, digest = stored.split('$')
    actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                            dklen=len(base64.b64decode(digest)))
    return hmac.compare_digest(actual, base64.b64decode(digest))


def password_problems(password: str, email: str = '', name: str = '') -> str | None:
    """Why a new password is not acceptable, or None."""
    if len(password) < MIN_PASSWORD:
        return f'Use at least {MIN_PASSWORD} characters.'
    if len(password) > 128:
        return 'Use at most 128 characters.'
    lowered = password.lower()
    local = email.split('@')[0].lower()
    if (local and len(local) >= 4 and local in lowered) or any(
            part and len(part) >= 4 and part.lower() in lowered for part in name.split()):
        return 'Do not use your name or e-mail in the password.'
    if len(set(password)) < 5:
        return 'Use a less repetitive password.'
    if lowered in {'password123', 'politex2026', 'sangamner123', 'qwerty12345', '1234567890'}:
        return 'This password is too common.'
    return None


def temporary_password() -> str:
    """Readable one-time password, e.g. 'kite-river-4821-moon'."""
    words = ['kite', 'river', 'moon', 'lamp', 'rice', 'mango', 'tiger', 'cloud', 'stone', 'leaf',
             'pearl', 'drum', 'flute', 'lotus', 'bridge', 'canal', 'wheat', 'storm', 'ember', 'maple']
    return f'{secrets.choice(words)}-{secrets.choice(words)}-{secrets.randbelow(9000) + 1000}-{secrets.choice(words)}'


# ------------------------------------------------------------------ audit

def client_ip(request: Request | None) -> str | None:
    if request is None or request.client is None:
        return None
    return request.client.host


def audit(action: str, table: str, key: str, user_code: str | None, request: Request | None = None,
          changes: str | None = None, cur=None) -> None:
    """One row in dbo.audit_log. Pass `cur` to write inside an open transaction."""
    sql = ('INSERT INTO dbo.audit_log (table_name, record_key, action, changes, user_code, ip_address) '
           'VALUES (?, ?, ?, ?, ?, ?)')
    # dbo.audit_log.changes must be JSON
    note = None if changes is None else json.dumps({'note': changes}, ensure_ascii=False)
    params = (table, key[:64], action, note, user_code, client_ip(request))
    if cur is not None:
        cur.execute(sql, *params)
    else:
        with transaction() as c:
            c.execute(sql, *params)


# ------------------------------------------------------------------ current user

@dataclass
class CurrentUser:
    code: str
    name: str
    email: str
    role: str
    role_name: str
    permissions: set[str] = field(default_factory=set)
    geo_scope: str | None = None
    geo_scope_name: str | None = None
    department: str | None = None
    must_change_password: bool = False
    session_id: int = 0

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    def public(self) -> dict:
        return {
            'code': self.code, 'name': self.name, 'email': self.email, 'role': self.role,
            'roleName': self.role_name, 'permissions': sorted(self.permissions), 'geoScope': self.geo_scope,
            'geoScopeName': self.geo_scope_name, 'department': self.department,
            'mustChangePassword': self.must_change_password,
        }


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _token_from(request: Request) -> str | None:
    header = request.headers.get('authorization', '')
    if header.lower().startswith('bearer '):
        return header[7:].strip() or None
    return request.cookies.get(COOKIE)


def load_user(code: str, session_id: int = 0) -> CurrentUser | None:
    row = query_one(
        """SELECT u.code, u.full_name, u.email, u.role_code, r.name_en AS role_name, u.geo_scope,
                  g.name_en AS geo_name, u.department_code, u.must_change_password, u.active
           FROM dbo.app_user u JOIN dbo.role r ON r.code = u.role_code
           LEFT JOIN dbo.geo_node g ON g.code = u.geo_scope
           WHERE u.code = ?""", code)
    if row is None or not row['active']:
        return None
    perms = {p['permission_code'] for p in query(
        'SELECT permission_code FROM dbo.role_permission WHERE role_code = ?', row['role_code'])}
    return CurrentUser(row['code'], row['full_name'], row['email'], row['role_code'], row['role_name'], perms,
                       row['geo_scope'], row['geo_name'], row['department_code'], bool(row['must_change_password']),
                       session_id)


def unauthenticated(message: str = 'Please sign in.') -> ApiProblem:
    return ApiProblem(401, 'UNAUTHENTICATED', message)


# Paths a user who must change their password may still use
_PASSWORD_CHANGE_PATHS = ('/api/auth/me', '/api/auth/change-password', '/api/auth/logout')


def current_user(request: Request) -> CurrentUser:
    """FastAPI dependency: the signed-in user, or 401."""
    cached = getattr(request.state, 'user', None)
    if cached is not None:
        return cached
    token = _token_from(request)
    if not token:
        raise unauthenticated()
    settings = get_settings()
    session = query_one(
        """SELECT session_id, user_code, expires_at, last_seen_at FROM dbo.auth_session
           WHERE token_hash = ? AND revoked_at IS NULL""", _token_hash(token))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if session is None:
        raise unauthenticated('Your session has ended. Please sign in again.')
    expires = datetime.fromisoformat(session['expires_at'].rstrip('Z'))
    last_seen = datetime.fromisoformat(session['last_seen_at'].rstrip('Z'))
    if expires <= now or last_seen + timedelta(minutes=settings.session_idle_minutes) <= now:
        with transaction() as cur:
            cur.execute('UPDATE dbo.auth_session SET revoked_at = SYSUTCDATETIME() WHERE session_id = ?',
                        session['session_id'])
        raise unauthenticated('Your session has ended. Please sign in again.')
    user = load_user(session['user_code'], session['session_id'])
    if user is None:
        raise unauthenticated('This account is disabled.')
    if (now - last_seen).total_seconds() > 60:
        with transaction() as cur:
            cur.execute('UPDATE dbo.auth_session SET last_seen_at = SYSUTCDATETIME() WHERE session_id = ?',
                        session['session_id'])
    if user.must_change_password and request.url.path not in _PASSWORD_CHANGE_PATHS:
        raise ApiProblem(403, 'PASSWORD_CHANGE_REQUIRED', 'Set a new password before continuing.')
    request.state.user = user
    return user


def require(*permissions: str):
    """Dependency factory: the user must hold every listed permission."""

    def check(request: Request, user: CurrentUser = Depends(current_user)) -> CurrentUser:
        missing = [p for p in permissions if not user.can(p)]
        if missing:
            audit('DENIED', 'permission', ','.join(missing), user.code, request, request.url.path[:300])
            raise ApiProblem(403, 'FORBIDDEN', 'Your role does not allow this. Ask the office coordinator.',
                             {'missing': missing})
        return user

    return check


def require_any(*permissions: str):
    """Dependency factory: the user must hold at least one listed permission."""

    def check(request: Request, user: CurrentUser = Depends(current_user)) -> CurrentUser:
        if not any(user.can(p) for p in permissions):
            audit('DENIED', 'permission', '|'.join(permissions), user.code, request, request.url.path[:300])
            raise ApiProblem(403, 'FORBIDDEN', 'Your role does not allow this. Ask the office coordinator.',
                             {'anyOf': list(permissions)})
        return user

    return check


# ------------------------------------------------------------------ sessions

def start_session(user_code: str, request: Request) -> tuple[str, datetime]:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) + timedelta(
        hours=get_settings().session_hours)
    with transaction() as cur:
        cur.execute("""INSERT INTO dbo.auth_session (token_hash, user_code, expires_at, ip_address, user_agent)
                       VALUES (?, ?, ?, ?, ?)""",
                    _token_hash(token), user_code, expires, client_ip(request),
                    (request.headers.get('user-agent') or '')[:300])
    return token, expires


def end_session(request: Request) -> None:
    token = _token_from(request)
    if token:
        with transaction() as cur:
            cur.execute('UPDATE dbo.auth_session SET revoked_at = SYSUTCDATETIME() '
                        'WHERE token_hash = ? AND revoked_at IS NULL', _token_hash(token))


def end_all_sessions(user_code: str, keep_session_id: int | None = None, cur=None) -> None:
    sql = ('UPDATE dbo.auth_session SET revoked_at = SYSUTCDATETIME() '
           'WHERE user_code = ? AND revoked_at IS NULL AND session_id <> ?')
    if cur is not None:
        cur.execute(sql, user_code, keep_session_id or 0)
    else:
        with transaction() as c:
            c.execute(sql, user_code, keep_session_id or 0)
