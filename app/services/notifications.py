"""
Notifications for the bell in the header (dbo.notification, read state per user in dbo.notification_read).

- notify(): one row, raised by the API inside its transaction (a new invitation, an event moved or cancelled).
  The person who caused it has it marked read, so they are not told what they just did.
- run_event_reminders(): every few minutes from the scheduler (app/services/alert_job.py). For events still
  INVITED or ACCEPTED it raises "coming up" once the event is within 24 hours, and "starting soon" once it is
  within the event's remind_minutes. A unique index on (event, kind, start time) keeps it to one each, even with
  several API processes; an event moved to a new time gets fresh reminders.
"""

import logging

from app.core.db import connect

log = logging.getLogger('politex.notifications')


def notify(cur, kind: str, title: str, detail: str | None = None, link: str | None = None,
           event_id: int | None = None, geo_code: str | None = None, by: str | None = None) -> None:
    cur.execute("""INSERT INTO dbo.notification (kind, title, detail, link, event_id, geo_code, created_by)
                   OUTPUT INSERTED.notification_id VALUES (?, ?, ?, ?, ?, ?, ?)""",
                kind, title[:200], detail[:500] if detail else None, link, event_id, geo_code, by)
    notification_id = cur.fetchone()[0]
    if by:
        cur.execute('INSERT INTO dbo.notification_read (notification_id, user_code) VALUES (?, ?)',
                    notification_id, by)


# India time for the text; the link opens the calendar on the event's day
_REMINDERS = """
INSERT INTO dbo.notification (kind, title, detail, link, event_id, geo_code, for_starts_at)
SELECT ?,
       LEFT(CASE WHEN e.status = 'INVITED' THEN N'Reply pending – ' ELSE N'' END + ? + e.title, 200),
       LEFT(FORMAT(DATEADD(MINUTE, 330, e.starts_at), 'ddd d MMM, h:mm tt') + COALESCE(N' · ' + e.venue, N''), 500),
       CONCAT('/events?date=', FORMAT(DATEADD(MINUTE, 330, e.starts_at), 'yyyy-MM-dd'), '&event=', e.event_id),
       e.event_id, e.geo_code, e.starts_at
FROM dbo.event e
WHERE e.status IN ('INVITED', 'ACCEPTED')
  AND e.starts_at > SYSUTCDATETIME() AND {window}
  AND NOT EXISTS (SELECT 1 FROM dbo.notification n
                  WHERE n.event_id = e.event_id AND n.kind = ? AND n.for_starts_at = e.starts_at)
"""


def run_event_reminders() -> int | None:
    """One run. Returns how many reminders were raised, or None if the run failed."""
    soon = 'e.remind_minutes > 0 AND e.starts_at <= DATEADD(MINUTE, e.remind_minutes, SYSUTCDATETIME())'
    # Not when "starting soon" already covers it
    day = ('e.starts_at <= DATEADD(HOUR, 24, SYSUTCDATETIME()) '
           'AND e.starts_at > DATEADD(MINUTE, e.remind_minutes, SYSUTCDATETIME())')
    raised = 0
    try:
        with connect() as conn:
            cur = conn.cursor()
            for kind, prefix, window in (('REMINDER_SOON', 'Starting soon: ', soon),
                                         ('REMINDER_DAY', 'Coming up: ', day)):
                try:
                    cur.execute(_REMINDERS.format(window=window), kind, prefix, kind)
                    raised += max(cur.rowcount, 0)
                    conn.commit()
                except Exception as error:
                    conn.rollback()
                    # Another process raised the same reminder a moment earlier: nothing lost
                    if '2601' not in str(error) and '2627' not in str(error):
                        raise
        if raised:
            log.info('event reminders: %s raised', raised)
        return raised
    except Exception:
        log.exception('event reminders: run failed')
        return None
