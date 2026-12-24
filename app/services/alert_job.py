"""
Runs dbo.usp_run_alert_rules every hour (SQL Server Express has no SQL Agent).

- One run at a time across every API process: a SQL Server application lock (sp_getapplock). A process that
  cannot get it skips that run.
- Safe to repeat: the procedure never raises a second open alert for the same rule and place (and category),
  or for the same complaint, and closes alerts whose complaint is no longer open.
- Each run is logged: how long it took and how many alerts it opened and closed.
"""

import logging
import time
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from app.core.config import get_settings
from app.core.db import connect

log = logging.getLogger('politex.alerts')
LOCK = 'politex.usp_run_alert_rules'

_scheduler: BackgroundScheduler | None = None


def run_alert_rules() -> dict | None:
    """One run. Returns the counts, or None if another process holds the lock or the run failed."""
    started = time.monotonic()
    try:
        with connect() as conn:
            cur = conn.cursor()
            cur.execute("""SET NOCOUNT ON; DECLARE @r INT;
                           EXEC @r = sp_getapplock @Resource = ?, @LockMode = 'Exclusive',
                                                   @LockOwner = 'Session', @LockTimeout = 0;
                           SELECT @r AS r;""", LOCK)
            if cur.fetchone()[0] < 0:
                log.info('alert rules: skipped, another process is running them')
                return None
            try:
                count = ('SELECT (SELECT COUNT(*) FROM dbo.alert WHERE resolved_at IS NULL), '
                         '(SELECT COUNT(*) FROM dbo.alert)')
                open_before, all_before = cur.execute(count).fetchone()
                cur.execute('EXEC dbo.usp_run_alert_rules')
                conn.commit()
                open_after, all_after = cur.execute(count).fetchone()
                raised = all_after - all_before
                result = {'raised': raised, 'closed': open_before + raised - open_after, 'open': open_after,
                          'seconds': round(time.monotonic() - started, 2)}
                log.info('alert rules: %(raised)s raised, %(closed)s closed, %(open)s open (%(seconds)ss)',
                         result)
                return result
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.execute("EXEC sp_releaseapplock @Resource = ?, @LockOwner = 'Session'", LOCK)
                conn.commit()
    except Exception:
        log.exception('alert rules: run failed')
        return None


def _retention() -> None:
    from app.services.privacy import run_retention
    try:
        run_retention()
    except Exception:
        log.exception('retention: run failed')


def _event_reminders() -> None:
    from app.services.notifications import run_event_reminders
    run_event_reminders()


def start() -> None:
    global _scheduler
    settings = get_settings()
    if not settings.alert_job_enabled or _scheduler is not None:
        return
    _scheduler = BackgroundScheduler(timezone='Asia/Kolkata')
    # First run a minute after start-up, then every interval; a missed run is merged, not repeated
    _scheduler.add_job(run_alert_rules, 'interval', minutes=settings.alert_job_minutes, id='alert-rules',
                       next_run_time=datetime.now(_scheduler.timezone) + timedelta(minutes=1),
                       coalesce=True, max_instances=1, replace_existing=True)
    # Retention: citizen details of long-closed complaints, once a day (nothing while no period is set)
    _scheduler.add_job(_retention, 'cron', hour=2, minute=30, id='retention', coalesce=True, max_instances=1,
                       replace_existing=True)
    # Event reminders ("coming up", "starting soon"): often, so a 1-hour reminder is not late
    _scheduler.add_job(_event_reminders, 'interval', minutes=5, id='event-reminders',
                       next_run_time=datetime.now(_scheduler.timezone) + timedelta(seconds=30),
                       coalesce=True, max_instances=1, replace_existing=True)
    _scheduler.start()
    log.info('alert rules: scheduled every %s minutes; retention daily at 02:30; event reminders every 5 minutes',
             settings.alert_job_minutes)


def stop() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
