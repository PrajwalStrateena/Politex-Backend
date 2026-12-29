"""
Office figures for the AI assistant: live counts from the office's own records, so it can answer "how many
complaints did we resolve this month?" or write a report of the work done, instead of guessing.

Counts and public place names only: no citizen names, mobiles, addresses or complaint text ever go into the
prompt. Field staff get the figures of their own area (the same rule as the dashboard). Complaints, Work done,
events and alerts only: the chat runs on the casework side of the purpose wall and never reads campaign data.
"""

from datetime import date, datetime, timedelta, timezone

from app.core.auth import CurrentUser
from app.core.db import query, query_one

IST = timezone(timedelta(minutes=330))
# The day a complaint was resolved, in India
DONE_ON = "CAST(DATEADD(MINUTE, 330, COALESCE(resolved_at, closed_at)) AS DATE)"
RECEIVED_ON = 'CAST(DATEADD(MINUTE, 330, received_at) AS DATE)'
RESOLVED = "status_code IN ('RESOLVED', 'CLOSED')"


def _periods(today: date) -> list[tuple[str, date, date]]:
    """(label, first day, last day), India dates."""
    week = today - timedelta(days=today.weekday())
    month = today.replace(day=1)
    last_month_end = month - timedelta(days=1)
    quarter = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
    # Indian financial year: 1 April to 31 March
    fy = date(today.year if today.month >= 4 else today.year - 1, 4, 1)
    return [
        ('Today', today, today),
        ('Yesterday', today - timedelta(days=1), today - timedelta(days=1)),
        (f'This week (from Monday {week:%d %b})', week, today),
        ('Last week (Monday to Sunday)', week - timedelta(days=7), week - timedelta(days=1)),
        (f'This month ({today:%B %Y})', month, today),
        (f'Last month ({last_month_end:%B %Y})', last_month_end.replace(day=1), last_month_end),
        ('This quarter', quarter, today),
        (f'This calendar year ({today.year})', date(today.year, 1, 1), today),
        (f'Financial year {fy.year}-{str(fy.year + 1)[-2:]} (from 1 April)', fy, today),
        ('Last 30 days', today - timedelta(days=29), today),
        ('Last 12 months', today - timedelta(days=364), today),
    ]


def _table(head: list[str], rows: list[list]) -> str:
    if not rows:
        return '(none)'
    lines = ['| ' + ' | '.join(head) + ' |', '|' + '---|' * len(head)]
    lines += ['| ' + ' | '.join('' if v is None else str(v) for v in r) + ' |' for r in rows]
    return '\n'.join(lines)


def build(user: CurrentUser) -> str | None:
    """The office figures as Markdown for the system prompt; None for roles that may not see complaints."""
    if not user.can('grievances.view'):
        return None
    now = datetime.now(IST)
    today = now.date()
    area, params = '', []
    if user.geo_scope:
        area, params = ' AND geo_code IN (SELECT code FROM dbo.fn_geo_descendants(?))', [user.geo_scope]
    area_name = None
    if user.geo_scope:
        row = query_one('SELECT name_en AS n FROM dbo.geo_node WHERE code = ?', user.geo_scope)
        area_name = row['n'] if row else user.geo_scope
    out = [f'Figures as of {now:%d %B %Y, %H:%M} (India time)'
           + (f', for {area_name} only (the user\'s area)' if area_name else ', whole constituency') + '.']

    # Complaints in each period: received and resolved
    periods = _periods(today)
    parts, values = [], []
    for i, (_, first, last) in enumerate(periods):
        parts.append(f"SUM(CASE WHEN {RECEIVED_ON} BETWEEN ? AND ? THEN 1 ELSE 0 END) AS r{i}, "
                     f"SUM(CASE WHEN {RESOLVED} AND {DONE_ON} BETWEEN ? AND ? THEN 1 ELSE 0 END) AS d{i}")
        values += [first, last, first, last]
    totals = query_one(
        f"""SELECT COUNT(*) AS total, SUM(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) AS open_n,
                   SUM(CASE WHEN is_overdue = 1 THEN 1 ELSE 0 END) AS overdue,
                   SUM(CASE WHEN {RESOLVED} THEN 1 ELSE 0 END) AS resolved,
                   AVG(CASE WHEN {RESOLVED} THEN DATEDIFF(HOUR, received_at, COALESCE(resolved_at, closed_at))
                       / 24.0 END) AS avg_days,
                   {', '.join(parts)}
            FROM dbo.vw_complaint_list WHERE 1 = 1{area}""", *values, *params)
    out.append('\n### Complaints (grievances)')
    out.append(f"All time: {totals['total'] or 0} received, {totals['resolved'] or 0} resolved or closed, "
               f"{totals['open_n'] or 0} still open, of which {totals['overdue'] or 0} overdue. "
               + (f"Average time to resolve: {float(totals['avg_days']):.1f} days."
                  if totals['avg_days'] is not None else ''))
    out.append(_table(['Period', 'From', 'To', 'Received', 'Resolved or closed'],
                      [[label, f'{a:%d %b %Y}', f'{b:%d %b %Y}', totals[f'r{i}'] or 0, totals[f'd{i}'] or 0]
                       for i, (label, a, b) in enumerate(periods)]))

    months = query(
        f"""SELECT FORMAT(d, 'MMM yyyy') AS month, SUM(r) AS received, SUM(x) AS resolved FROM (
              SELECT DATEFROMPARTS(YEAR({RECEIVED_ON}), MONTH({RECEIVED_ON}), 1) AS d, 1 AS r, 0 AS x
              FROM dbo.vw_complaint_list WHERE received_at >= DATEADD(MONTH, -12, SYSUTCDATETIME()){area}
              UNION ALL
              SELECT DATEFROMPARTS(YEAR({DONE_ON}), MONTH({DONE_ON}), 1), 0, 1
              FROM dbo.vw_complaint_list
              WHERE {RESOLVED} AND COALESCE(resolved_at, closed_at) >= DATEADD(MONTH, -12, SYSUTCDATETIME()){area}
            ) m GROUP BY d ORDER BY d""", *params, *params)
    out.append('\nBy month (last 12 months):')
    out.append(_table(['Month', 'Received', 'Resolved'], [[m['month'], m['received'], m['resolved']] for m in months]))

    status = query(f"""SELECT MAX(status_name) AS name, COUNT(*) AS n FROM dbo.vw_complaint_list WHERE 1 = 1{area}
                       GROUP BY status_code ORDER BY MIN(status_sort)""", *params) if _has('status_sort') else query(
        f"""SELECT MAX(status_name) AS name, COUNT(*) AS n FROM dbo.vw_complaint_list WHERE 1 = 1{area}
            GROUP BY status_code ORDER BY COUNT(*) DESC""", *params)
    out.append('\nBy status now: ' + '; '.join(f"{s['name']} {s['n']}" for s in status))

    # By issue and by village: all time, and resolved this month, last month and this year, so a report for those
    # periods can be split without guessing
    year = date(today.year, 1, 1)
    month = today.replace(day=1)
    last_month = (month - timedelta(days=1)).replace(day=1)
    split = f"""COUNT(*) AS received, SUM(CASE WHEN {RESOLVED} THEN 1 ELSE 0 END) AS resolved,
                SUM(CASE WHEN {RECEIVED_ON} >= ? THEN 1 ELSE 0 END) AS received_month,
                SUM(CASE WHEN {RESOLVED} AND {DONE_ON} >= ? THEN 1 ELSE 0 END) AS resolved_month,
                SUM(CASE WHEN {RESOLVED} AND {DONE_ON} >= ? AND {DONE_ON} < ? THEN 1 ELSE 0 END) AS resolved_last,
                SUM(CASE WHEN {RESOLVED} AND {DONE_ON} >= ? THEN 1 ELSE 0 END) AS resolved_year,
                SUM(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) AS open_n,
                SUM(CASE WHEN is_overdue = 1 THEN 1 ELSE 0 END) AS overdue"""
    split_params = [month, month, last_month, month, year]
    head = ['Received (all time)', 'Resolved (all time)', f'Received in {today:%b %Y}', f'Resolved in {today:%b %Y}',
            f'Resolved in {last_month:%b %Y}', f'Resolved in {today.year}', 'Open now', 'Overdue now']

    def cells(r: dict) -> list:
        return [r['received'], r['resolved'], r['received_month'], r['resolved_month'], r['resolved_last'],
                r['resolved_year'], r['open_n'], r['overdue']]

    categories = query(f"""SELECT MAX(category_name) AS name, {split} FROM dbo.vw_complaint_list WHERE 1 = 1{area}
                           GROUP BY category_code ORDER BY COUNT(*) DESC""", *split_params, *params)
    out.append('\nBy issue (every issue):')
    out.append(_table(['Issue', *head], [[c['name'], *cells(c)] for c in categories]))

    places = query(f"""SELECT MAX(place_name) AS name, {split} FROM dbo.vw_complaint_list
                       WHERE geo_code IS NOT NULL{area} GROUP BY geo_code
                       ORDER BY COUNT(*) DESC, MAX(place_name)""", *split_params, *params)
    shown = places[:40]
    out.append(f'\nBy village or ward ({len(shown)} of the {len(places)} places with complaints, most complaints '
               'first' + ('; the rest have fewer' if len(places) > len(shown) else '') + '):')
    out.append(_table(['Village / ward', *head], [[p['name'], *cells(p)] for p in shown]))

    departments = query(
        f"""SELECT TOP 10 MAX(department_name) AS name, SUM(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) AS open_n,
                   SUM(CASE WHEN is_overdue = 1 THEN 1 ELSE 0 END) AS overdue
            FROM dbo.vw_complaint_list WHERE 1 = 1{area} GROUP BY department_code
            HAVING SUM(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) > 0 ORDER BY 2 DESC""", *params) \
        if _has('department_name') else []
    if departments:
        out.append('\nOpen complaints by government office: ' + '; '.join(
            f"{d['name']} {d['open_n']} open ({d['overdue']} overdue)" for d in departments))

    # Work done: people helped outside complaints, and scheme work
    wscope, wparams = '', []
    if user.geo_scope:
        wscope, wparams = ' AND w.geo_code IN (SELECT code FROM dbo.fn_geo_descendants(?))', [user.geo_scope]
    month = today.replace(day=1)
    work = query(
        f"""SELECT t.name_en AS name, COUNT(*) AS people,
                   SUM(CASE WHEN w.work_date >= ? THEN 1 ELSE 0 END) AS this_year,
                   SUM(CASE WHEN w.work_date >= ? THEN 1 ELSE 0 END) AS this_month
            FROM dbo.work_record w JOIN dbo.work_type t ON t.code = w.work_type WHERE 1 = 1{wscope}
            GROUP BY t.name_en, t.sort_order ORDER BY t.sort_order""", year, month, *wparams)
    out.append('\n### Work done (people helped outside complaints)')
    out.append(f"{sum(w['people'] for w in work)} people helped in all, {sum(w['this_year'] for w in work)} in "
               f"{today.year}, {sum(w['this_month'] for w in work)} this month.")
    out.append(_table(['Type of help', 'People (all time)', f'In {today.year}', 'This month'],
                      [[w['name'], w['people'], w['this_year'], w['this_month']] for w in work]))
    gscope = wscope.replace('w.geo_code', 'g.geo_code')
    schemes = query(
        f"""SELECT TOP 20 g.title, g.work_date AS day, n.name_en AS place,
                   (SELECT COUNT(*) FROM dbo.work_record w WHERE w.scheme_work_id = g.scheme_work_id) AS people
            FROM dbo.scheme_work g JOIN dbo.geo_node n ON n.code = g.geo_code WHERE 1 = 1{gscope}
            ORDER BY g.work_date DESC""", *wparams)
    out.append('\nScheme work (one piece of work that helped many people), newest first:')
    out.append(_table(['Scheme or work', 'Date', 'Village', 'People helped'],
                      [[s['title'], f"{s['day']:%d %b %Y}" if hasattr(s['day'], 'strftime') else s['day'],
                        s['place'], s['people']] for s in schemes]))

    if user.can('events.view') and not user.geo_scope:
        ev = query_one(
            """SELECT SUM(CASE WHEN starts_at >= SYSUTCDATETIME() AND starts_at < DATEADD(DAY, 7, SYSUTCDATETIME())
                               AND status IN ('INVITED', 'ACCEPTED') THEN 1 ELSE 0 END) AS week,
                      SUM(CASE WHEN starts_at >= SYSUTCDATETIME() AND status = 'INVITED' THEN 1 ELSE 0 END) AS pending,
                      SUM(CASE WHEN status = 'ATTENDED' AND YEAR(starts_at) = YEAR(SYSUTCDATETIME()) THEN 1 ELSE 0 END)
                        AS attended
               FROM dbo.event""")
        out.append('\n### Events (invitations to the MLA)')
        out.append(f"{ev['week'] or 0} in the next 7 days; {ev['pending'] or 0} upcoming invitations not yet "
                   f"answered; {ev['attended'] or 0} attended in {today.year}.")

    alerts = query("""SELECT severity, COUNT(*) AS n FROM dbo.alert WHERE resolved_at IS NULL
                      GROUP BY severity""") if not user.geo_scope else []
    if alerts:
        out.append('\nOpen alerts: ' + ', '.join(f"{a['n']} {a['severity']}" for a in alerts) + '.')
    return '\n'.join(out)


_columns: set[str] | None = None


def _has(column: str) -> bool:
    """Whether vw_complaint_list has this column (older databases lack some)."""
    global _columns
    if _columns is None:
        _columns = {r['c'].lower() for r in query(
            "SELECT name AS c FROM sys.columns WHERE object_id = OBJECT_ID('dbo.vw_complaint_list')")}
    return column.lower() in _columns


INSTRUCTION = """## The office's own records
Below are live figures from this MLA office's own records in Politex (complaints, work done, scheme work, events,
alerts). When the user asks about the office's work ("how many complaints have we resolved", "report of work
done this month", "which village has most pending complaints"), answer from these figures:
- Quote the numbers exactly as given, always with the period they cover. Never estimate or round them, and
  never use [verify: …] for them: they are the office's own data.
- For a report, use a short title, the key numbers first, then a table, then 2-3 observations (e.g. pending
  and overdue work that needs attention). Use the period the user asked for; if it is not listed below, say
  which listed periods are available.
- These are counts only. Names and mobile numbers of citizens are deliberately not given to you (they never
  leave the office's computer). If the user asks for names or phone numbers, give the counts, then tell them
  to click "Export" under your answer and choose "Download PDF" or "Download Excel": the file lists the
  people with their names and mobile numbers for the same list, period and village as the question, straight
  from the office's records. To get a different list, they ask a new question naming it (e.g. "pending
  complaints in Junegaon last month"). Never invent names or numbers.
- When writing posts or speeches, you may use these figures as facts about the office's work.

"""


def prompt_block(user: CurrentUser) -> str:
    facts = build(user)
    return INSTRUCTION + facts if facts else ''
