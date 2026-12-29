"""
AI suggestions queue (P04, migration 027): every answer an AI model gives inside the screens is stored as a
suggestion, never written into a record. Staff apply it themselves, and what they did is recorded:
ACCEPTED (used as it was), EDITED (used after changes) or REJECTED (not used).

- record(): the suggestion with its model, prompt version, tokens, cost in rupees and the model's confidence.
- settle_triage(): when a complaint is saved from a form that used a triage suggestion, the outcome follows from
  comparing what was saved with what was suggested.
- decide(): the draft dialogs report copy / share (accepted or edited) and discard (rejected).
- stats(): accept and edit rates per task and model, and the cost, for the scoreboard (E03).
Every decision is also written to the audit log.
"""

import json
from typing import Literal

import pyodbc

from app.core.auth import CurrentUser, audit
from app.core.config import get_settings
from app.core.db import query, query_one, transaction
from app.core.errors import ApiProblem, not_found
from app.services.llm import TextReply

Task = Literal['COMPLAINT_TRIAGE', 'CITIZEN_REPLY', 'EVENT_MESSAGE', 'BRIEFING']
Outcome = Literal['ACCEPTED', 'EDITED', 'REJECTED']

# Change the version whenever a task's prompt changes, so results can be compared prompt by prompt
PROMPT_VERSIONS: dict[str, str] = {
    'COMPLAINT_TRIAGE': 'triage-2026-12-26',
    'CITIZEN_REPLY': 'reply-2026-12-21',
    'EVENT_MESSAGE': 'event-2026-12-21',
    'BRIEFING': 'briefing-2026-12-21',
}


def cost_inr(reply: TextReply) -> float:
    """What the answer cost: nothing on this computer, else the cloud price per million tokens in rupees."""
    if reply.private:
        return 0.0
    s = get_settings()
    usd = reply.tokens_in * s.doc_price_in_usd_per_m / 1e6 + reply.tokens_out * s.doc_price_out_usd_per_m / 1e6
    return round(usd * s.usd_to_inr, 4)


def record(task: Task, table: str, key: str, reply: TextReply, suggestion: dict, user: CurrentUser,
           confidence: float | None = None) -> int:
    with transaction() as cur:
        # The suggestion can be longer than 4,000 characters: sent as NVARCHAR(MAX), not legacy NTEXT
        cur.setinputsizes([None] * 11 + [(pyodbc.SQL_WVARCHAR, 0, 0), None])
        cur.execute("""INSERT INTO dbo.ai_suggestion (task, record_table, record_key, provider, model, on_this_computer,
                                                       prompt_version, tokens_in, tokens_out, cost_inr, confidence,
                                                       suggestion, created_by)
                       OUTPUT INSERTED.suggestion_id VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    task, table, key[:64], reply.provider[:60], reply.model[:100], reply.private,
                    PROMPT_VERSIONS[task], reply.tokens_in, reply.tokens_out, cost_inr(reply), confidence,
                    json.dumps(suggestion, ensure_ascii=False), user.code)
        return cur.fetchone()[0]


def _save_outcome(cur, suggestion_id: int, outcome: Outcome, final: dict | None, user: CurrentUser, request,
                  key: str | None = None) -> None:
    cur.setinputsizes([None, (pyodbc.SQL_WVARCHAR, 0, 0), None, None, None])
    cur.execute("""UPDATE dbo.ai_suggestion SET outcome = ?, final_value = ?, decided_by = ?, decided_at = SYSUTCDATETIME(),
                                               record_key = COALESCE(?, record_key)
                   WHERE suggestion_id = ? AND outcome IS NULL""",
                outcome, json.dumps(final, ensure_ascii=False) if final is not None else None, user.code, key,
                suggestion_id)
    if cur.rowcount:
        audit('UPDATE', 'ai_suggestion', str(suggestion_id), user.code, request, f'AI suggestion {outcome.lower()}',
              cur=cur)


def settle_triage(cur, suggestion_id: int, ticket: str, category: str, priority: str, user: CurrentUser,
                  request) -> None:
    """Inside the complaint's own transaction: ACCEPTED when the complaint kept the suggested category and
    priority, EDITED when staff changed either."""
    cur.execute("SELECT suggestion FROM dbo.ai_suggestion WHERE suggestion_id = ? AND task = 'COMPLAINT_TRIAGE' "
                'AND created_by = ? AND outcome IS NULL', suggestion_id, user.code)
    row = cur.fetchone()
    if row is None:  # unknown, someone else's or already settled: the complaint is saved all the same
        return
    suggested = json.loads(row[0])
    kept = suggested.get('category') == category and suggested.get('priority') == priority
    _save_outcome(cur, suggestion_id, 'ACCEPTED' if kept else 'EDITED', {'category': category, 'priority': priority},
                  user, request, key=ticket)


def decide(suggestion_id: int, outcome: Outcome, final_text: str | None, user: CurrentUser, request) -> dict:
    row = query_one('SELECT suggestion_id, task, outcome, created_by, record_key FROM dbo.ai_suggestion '
                    'WHERE suggestion_id = ?', suggestion_id)
    if row is None:
        raise not_found(f'AI suggestion {suggestion_id} not found')
    if row['created_by'] != user.code:
        raise ApiProblem(403, 'FORBIDDEN', 'Only the person who asked for this suggestion can record what they did.')
    if row['outcome'] is not None:
        return {'id': suggestion_id, 'outcome': row['outcome']}
    if outcome != 'REJECTED' and final_text is None:
        raise ApiProblem(422, 'VALIDATION', 'Send the text that was used.')
    if row['task'] == 'EVENT_MESSAGE' and final_text and row['record_key'].isdigit():
        # The inviter's name was filled in on this side: keep the slot, never the name
        event = query_one('SELECT inviter_name AS name FROM dbo.event WHERE event_id = ?', int(row['record_key']))
        if event and event['name']:
            final_text = final_text.replace(event['name'], '{NAME}')
    with transaction() as cur:
        _save_outcome(cur, suggestion_id, outcome, None if outcome == 'REJECTED' else {'text': final_text}, user,
                      request)
    return {'id': suggestion_id, 'outcome': outcome}


def stats(days: int = 30) -> list[dict]:
    return query("""SELECT task, model, COUNT(*) AS suggestions,
                           SUM(CASE WHEN outcome = 'ACCEPTED' THEN 1 ELSE 0 END) AS accepted,
                           SUM(CASE WHEN outcome = 'EDITED' THEN 1 ELSE 0 END) AS edited,
                           SUM(CASE WHEN outcome = 'REJECTED' THEN 1 ELSE 0 END) AS rejected,
                           SUM(CASE WHEN outcome IS NULL THEN 1 ELSE 0 END) AS undecided,
                           CAST(AVG(CAST(confidence AS FLOAT)) AS DECIMAL(4, 3)) AS avgConfidence,
                           SUM(cost_inr) AS costInr
                    FROM dbo.ai_suggestion WHERE created_at >= DATEADD(DAY, -?, SYSUTCDATETIME())
                    GROUP BY task, model ORDER BY task, suggestions DESC""", days)
