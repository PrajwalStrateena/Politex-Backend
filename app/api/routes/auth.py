"""
Sign-in.

POST /api/auth/login                       {email, password} -> sets the session cookie, returns the user
POST /api/auth/logout                      ends this session
GET  /api/auth/me                          the signed-in user and their permissions
POST /api/auth/change-password             {currentPassword, newPassword}; ends the user's other sessions
POST /api/auth/users/{code}/reset-password users.manage: one-time password, shown once; user must change it
"""

import time
from collections import defaultdict, deque
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from app.core.auth import (
    COOKIE,
    CurrentUser,
    audit,
    client_ip,
    current_user,
    end_all_sessions,
    end_session,
    hash_password,
    load_user,
    password_problems,
    require,
    start_session,
    temporary_password,
    verify_password,
)
from app.core.config import get_settings
from app.core.db import query_one, transaction
from app.core.errors import ApiProblem, invalid, not_found

router = APIRouter(prefix='/auth', tags=['auth'])

# Failed sign-ins per IP address in the last 15 minutes (in memory: resets when the API restarts)
_FAILURES_PER_IP = 30
_ip_failures: dict[str, deque] = defaultdict(deque)


def _too_many_from(ip: str | None) -> bool:
    window = _ip_failures[ip or '-']
    while window and window[0] < time.monotonic() - 900:
        window.popleft()
    return len(window) >= _FAILURES_PER_IP


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordIn(BaseModel):
    currentPassword: str = Field(min_length=1, max_length=128)
    newPassword: str = Field(min_length=1, max_length=128)


def _set_cookie(response: Response, token: str, expires: datetime) -> None:
    response.set_cookie(
        COOKIE, token, httponly=True, samesite='strict', secure=get_settings().cookie_secure, path='/api',
        expires=expires.replace(tzinfo=timezone.utc),
    )


@router.post('/login')
def login(body: LoginIn, request: Request, response: Response) -> dict:
    settings = get_settings()
    ip = client_ip(request)
    if _too_many_from(ip):
        raise ApiProblem(429, 'TOO_MANY_ATTEMPTS', 'Too many failed sign-ins from this computer. Try again in 15 minutes.')

    email = body.email.strip().lower()
    row = query_one("""SELECT code, password_hash, failed_logins, locked_until, active
                       FROM dbo.app_user WHERE LOWER(email) = ?""", email)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if row and row['locked_until'] and datetime.fromisoformat(row['locked_until'].rstrip('Z')) > now:
        audit('LOGIN_FAILED', 'app_user', row['code'], row['code'], request, 'locked')
        minutes = max(1, round((datetime.fromisoformat(row['locked_until'].rstrip('Z')) - now).total_seconds() / 60))
        raise ApiProblem(423, 'LOCKED', f'Too many wrong passwords. This account is locked for {minutes} more minute'
                                        f'{"" if minutes == 1 else "s"}.')

    ok = verify_password(body.password, row['password_hash'] if row else None)
    if not row or not ok or not row['active']:
        _ip_failures[ip or '-'].append(time.monotonic())
        if row:
            failures = row['failed_logins'] + 1
            lock = failures >= settings.login_max_failures
            with transaction() as cur:
                cur.execute("""UPDATE dbo.app_user SET failed_logins = ?,
                                 locked_until = CASE WHEN ? = 1 THEN DATEADD(MINUTE, ?, SYSUTCDATETIME()) END
                               WHERE code = ?""",
                            0 if lock else failures, 1 if lock else 0, settings.login_lockout_minutes, row['code'])
                audit('LOGIN_FAILED', 'app_user', row['code'], row['code'], request,
                      'locked' if lock else f'attempt {failures}', cur=cur)
        # Same message whether the e-mail exists or not
        raise ApiProblem(401, 'BAD_CREDENTIALS', 'E-mail or password is wrong.')

    with transaction() as cur:
        cur.execute('UPDATE dbo.app_user SET failed_logins = 0, locked_until = NULL, last_login_at = SYSUTCDATETIME() '
                    'WHERE code = ?', row['code'])
    token, expires = start_session(row['code'], request)
    audit('LOGIN', 'app_user', row['code'], row['code'], request)
    _set_cookie(response, token, expires)
    user = load_user(row['code'])
    return {'user': user.public(), 'expiresAt': expires.isoformat() + 'Z'}


@router.post('/logout', status_code=204)
def logout(request: Request, response: Response) -> None:
    user = getattr(request.state, 'user', None)
    end_session(request)
    if user:
        audit('LOGOUT', 'app_user', user.code, user.code, request)
    response.delete_cookie(COOKIE, path='/api')


@router.get('/me')
def me(user: CurrentUser = Depends(current_user)) -> dict:
    return user.public()


@router.post('/change-password', status_code=204)
def change_password(body: ChangePasswordIn, request: Request, user: CurrentUser = Depends(current_user)) -> None:
    stored = query_one('SELECT password_hash FROM dbo.app_user WHERE code = ?', user.code)['password_hash']
    if not verify_password(body.currentPassword, stored):
        raise invalid('Your current password is wrong.', [{'field': 'currentPassword', 'message': 'Wrong password'}])
    if body.newPassword == body.currentPassword:
        raise invalid('Choose a password different from the current one.',
                      [{'field': 'newPassword', 'message': 'Same as before'}])
    problem = password_problems(body.newPassword, user.email, user.name)
    if problem:
        raise invalid(problem, [{'field': 'newPassword', 'message': problem}])
    with transaction() as cur:
        cur.execute("""UPDATE dbo.app_user SET password_hash = ?, must_change_password = 0,
                         password_changed_at = SYSUTCDATETIME(), updated_at = SYSUTCDATETIME() WHERE code = ?""",
                    hash_password(body.newPassword), user.code)
        end_all_sessions(user.code, keep_session_id=user.session_id, cur=cur)
        audit('PASSWORD_CHANGE', 'app_user', user.code, user.code, request, cur=cur)


@router.post('/users/{code}/reset-password')
def reset_password(code: str, request: Request, admin: CurrentUser = Depends(require('users.manage'))) -> dict:
    target = query_one('SELECT code, full_name, email, active FROM dbo.app_user WHERE code = ?', code)
    if target is None:
        raise not_found(f'User {code} not found')
    if not target['active']:
        raise invalid('Activate the account before setting a password.')
    password = temporary_password()
    with transaction() as cur:
        cur.execute("""UPDATE dbo.app_user SET password_hash = ?, must_change_password = 1, failed_logins = 0,
                         locked_until = NULL, password_changed_at = SYSUTCDATETIME(), updated_at = SYSUTCDATETIME()
                       WHERE code = ?""", hash_password(password), code)
        end_all_sessions(code, cur=cur)
        audit('PASSWORD_RESET', 'app_user', code, admin.code, request, cur=cur)
    return {'code': code, 'email': target['email'], 'temporaryPassword': password,
            'message': f'Give this one-time password to {target["full_name"]} in person or by phone. '
                       'They must choose their own password when they first sign in.'}
