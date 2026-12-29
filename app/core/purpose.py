"""
Purpose wall (P02, migration 026): complaint records and election / campaign data are never read in the same
database session.

Every request for a casework screen (complaints, dashboard, alerts, Work done, Super Data, events, imports, privacy,
AI help) runs its database work as the user politex_casework; every request for campaign data (voter roll,
families, document reader, election history) as politex_campaign. SQL Server denies each the other's tables, so a
query joining them fails in the database, whatever the code says. Other requests (sign-in, masters, settings, audit
log) use only shared reference data and keep the connection's own user.

The purpose comes from the request path (PurposeMiddleware); app.core.db switches user on each connection
(EXECUTE AS USER ... WITH COOKIE, reverted before the connection is released). Scheduled jobs and the command line
set none.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

Purpose = Literal['casework', 'campaign']
USERS: dict[str, str] = {'casework': 'politex_casework', 'campaign': 'politex_campaign'}

# Longest matching prefix wins
_PREFIXES: list[tuple[str, Purpose]] = [
    ('/api/complaints', 'casework'), ('/api/dashboard', 'casework'), ('/api/alerts', 'casework'),
    ('/api/work-done', 'casework'), ('/api/super-data', 'casework'), ('/api/events', 'casework'),
    ('/api/notifications', 'casework'), ('/api/imports', 'casework'), ('/api/privacy', 'casework'),
    ('/api/ai', 'casework'), ('/api/chat', 'casework'), ('/api/reports', 'casework'),
    ('/api/voter-roll', 'campaign'), ('/api/families', 'campaign'), ('/api/documents', 'campaign'),
    ('/api/constituency', 'campaign'), ('/api/elections', 'campaign'), ('/api/representatives', 'campaign'),
    ('/api/lok-sabha', 'campaign'),
]

_current: ContextVar[Purpose | None] = ContextVar('politex_purpose', default=None)


def purpose_for(path: str) -> Purpose | None:
    best: tuple[int, Purpose | None] = (0, None)
    for prefix, purpose in _PREFIXES:
        if (path == prefix or path.startswith(prefix + '/')) and len(prefix) > best[0]:
            best = (len(prefix), purpose)
    return best[1]


def current_purpose() -> Purpose | None:
    return _current.get()


@contextmanager
def use_purpose(purpose: Purpose | None) -> Iterator[None]:
    token = _current.set(purpose)
    try:
        yield
    finally:
        _current.reset(token)


class PurposeMiddleware:
    """Sets the purpose of each API request from its path, before any route or dependency runs."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        token = _current.set(purpose_for(scope['path']))
        try:
            await self.app(scope, receive, send)
        finally:
            _current.reset(token)
