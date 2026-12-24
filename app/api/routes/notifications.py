"""
Notifications for the bell in the header: new invitations, events moved, cancelled, accepted or declined,
"coming up" (within 24 hours) and "starting soon" reminders. Raised by app/services/notifications.py.

GET  /api/notifications            the latest (limit, at most 50) and how many are unread, last 30 days
POST /api/notifications/{id}/read  mark one read for the signed-in user
POST /api/notifications/read-all   mark every one read for the signed-in user

Read state is per user. Event notifications are only shown to roles with events.view, and to field staff only
for events in their area.
"""

from fastapi import APIRouter, Depends

from app.core.auth import CurrentUser, current_user
from app.core.db import query, query_one, transaction
from app.core.errors import not_found

router = APIRouter(prefix='/notifications', tags=['notifications'])

KEEP_DAYS = 30


def _visible(user: CurrentUser) -> tuple[str, list]:
    where = [f'n.created_at >= DATEADD(DAY, -{KEEP_DAYS}, SYSUTCDATETIME())']
    params: list = []
    if not user.can('events.view'):
        where.append('n.event_id IS NULL')
    if user.geo_scope:
        where.append('n.geo_code IN (SELECT code FROM dbo.fn_geo_descendants(?))')
        params.append(user.geo_scope)
    return ' AND '.join(where), params


@router.get('')
def list_notifications(limit: int = 20, user: CurrentUser = Depends(current_user)) -> dict:
    clause, params = _visible(user)
    limit = min(max(limit, 1), 50)
    base = """FROM dbo.notification n
              LEFT JOIN dbo.notification_read r ON r.notification_id = n.notification_id AND r.user_code = ?"""
    items = query(f"""SELECT TOP (?) n.notification_id AS id, n.kind, n.title, n.detail, n.link, n.event_id AS eventId,
                             n.created_at AS createdAt, CAST(CASE WHEN r.read_at IS NULL THEN 0 ELSE 1 END AS BIT) AS [read]
                      {base} WHERE {clause} ORDER BY n.created_at DESC, n.notification_id DESC""",
                  limit, user.code, *params)
    unread = query_one(f'SELECT COUNT(*) AS n {base} WHERE {clause} AND r.read_at IS NULL',
                       user.code, *params)['n']
    return {'items': items, 'unread': unread}


@router.post('/{notification_id}/read', status_code=204)
def mark_read(notification_id: int, user: CurrentUser = Depends(current_user)) -> None:
    clause, params = _visible(user)
    if not query_one(f'SELECT 1 AS ok FROM dbo.notification n WHERE n.notification_id = ? AND {clause}',
                     notification_id, *params):
        raise not_found(f'Notification {notification_id} not found')
    with transaction() as cur:
        cur.execute("""INSERT INTO dbo.notification_read (notification_id, user_code)
                       SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM dbo.notification_read
                                                     WHERE notification_id = ? AND user_code = ?)""",
                    notification_id, user.code, notification_id, user.code)


@router.post('/read-all', status_code=204)
def mark_all_read(user: CurrentUser = Depends(current_user)) -> None:
    clause, params = _visible(user)
    with transaction() as cur:
        cur.execute(f"""INSERT INTO dbo.notification_read (notification_id, user_code)
                        SELECT n.notification_id, ? FROM dbo.notification n
                        WHERE {clause} AND NOT EXISTS (SELECT 1 FROM dbo.notification_read r
                                                       WHERE r.notification_id = n.notification_id AND r.user_code = ?)""",
                    user.code, *params, user.code)
