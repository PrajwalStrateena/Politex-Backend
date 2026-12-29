"""
AI help inside the screens, on the same providers as the assistant (app/services/llm.py).

GET  /api/ai/status                    which models are set up, and whether complaint text may be sent to one
POST /api/ai/complaint/suggest         category, priority and an English summary for a complaint being typed
POST /api/ai/complaint/{ticket}/reply  a short status message for the citizen (SMS / WhatsApp)
POST /api/ai/event/{id}/message        wishes for an event, or thanks for the invitation
POST /api/ai/briefing                  what needs attention, from the dashboard figures
POST /api/ai/suggestions/{id}/decision what staff did with a suggestion: ACCEPTED, EDITED or REJECTED (P04)
GET  /api/ai/suggestions/stats         accept / edit / reject rates, confidence and cost per task and model

Suggestions queue (P04, app/services/ai_suggestions.py): every answer is stored with its model, prompt version,
tokens, cost and (for triage) the model's confidence, and returned with a suggestionId. The AI never writes to a
record; staff apply the suggestion, and what they did is recorded and audited.

Privacy:
- Complaint text goes only to providers on this machine (Ollama) unless AI_CLOUD_FOR_CITIZEN_DATA=true
  (settings.citizen_data_providers). Free cloud tiers may use what is sent to train their models.
- Citizen names, mobiles, addresses are never sent: text passes through app/services/redact.py, the citizen is
  not named in the prompt, and event messages use a placeholder for the inviter's name, filled in afterwards.
- The briefing sends counts only (wards, categories, alerts), so any provider may answer it.
- Every call is audited (action AI): who, which record, which model, local or cloud. Never the text.
"""

import json
import re
from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.api.routes.alerts import scope_clause
from app.api.routes.complaints import _complaint_id
from app.api.routes.dashboard import area_clause, summary
from app.core.auth import CurrentUser, audit, require, require_any
from app.core.config import LLMProvider, get_settings
from app.core.db import query, query_one
from app.core.errors import ApiProblem, not_found
from app.services import ai_suggestions
from app.services.llm import LLMError, TextReply, complete_text
from app.services.prompts import GROUND_RULES
from app.services.redact import redact

router = APIRouter(prefix='/ai', tags=['ai'])

Language = Literal['mr', 'hi', 'en']
LANGUAGE_NAME = {'mr': 'Marathi (Devanagari script)', 'hi': 'Hindi (Devanagari script)', 'en': 'English'}
NAME_SLOT = '{NAME}'


def _constituency() -> str:
    from app.api.routes.chat import _constituency_name
    return _constituency_name()


async def _ask(providers: list[LLMProvider], system: str, user_text: str, max_tokens: int,
               temperature: float = 0.3) -> tuple[str, LLMProvider, TextReply]:
    """One answer from the first provider that responds, which provider it was, and the reply with its tokens."""
    if not providers:
        raise ApiProblem(503, 'AI_UNAVAILABLE', 'No AI model is set up for this. See Politex-Backend/.env.')
    settings = get_settings()
    try:
        result = await complete_text(providers, [{'role': 'system', 'content': system},
                                                 {'role': 'user', 'content': user_text}],
                                     temperature=temperature, max_tokens=max_tokens,
                                     timeout=settings.timeout_for(providers))
    except LLMError as error:
        raise ApiProblem(503, 'AI_UNAVAILABLE', str(error)) from error
    provider = next((p for p in providers if p.name == result.provider), providers[0])
    return result.text.strip(), provider, result


def _record(user: CurrentUser, request: Request, table: str, key: str, task: str, provider: LLMProvider) -> None:
    where = 'on this computer' if provider.private else 'cloud'
    audit('AI', table, key, user.code, request, f'{task} by {provider.name} ({provider.model}, {where})')


def _json_object(text: str) -> dict:
    """The first {...} in a model's answer (models sometimes wrap JSON in ``` fences or add a sentence)."""
    match = re.search(r'\{.*\}', text, re.DOTALL)
    if not match:
        raise ApiProblem(502, 'AI_BAD_ANSWER', 'The AI model did not give a usable answer. Try again.')
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError as error:
        raise ApiProblem(502, 'AI_BAD_ANSWER', 'The AI model did not give a usable answer. Try again.') from error


def _citizen_providers() -> list[LLMProvider]:
    providers = get_settings().citizen_data_providers
    if not providers:
        raise ApiProblem(503, 'AI_NO_PRIVATE_MODEL',
                         'Complaint text is only sent to an AI model running on this computer (Ollama), and none is '
                         'set up. See Politex-Backend/.env.')
    return providers


# ------------------------------------------------------------------ status

@router.get('/status')
def status() -> dict:
    settings = get_settings()
    return {
        'available': bool(settings.providers),
        'citizenData': bool(settings.citizen_data_providers),
        'cloudForCitizenData': settings.ai_cloud_for_citizen_data,
        'providers': [{'name': p.name, 'model': p.model, 'private': p.private} for p in settings.providers],
    }


# ------------------------------------------------------------------ complaint: suggest

class SuggestIn(BaseModel):
    description: str = Field(min_length=10, max_length=4000)


@router.post('/complaint/suggest')
async def suggest(body: SuggestIn, request: Request,
                  user: CurrentUser = Depends(require('grievances.assign'))) -> dict:
    """Category, priority and a one-line English summary for complaint text (also Marathi typed in English)."""
    providers = _citizen_providers()
    categories = await run_in_threadpool(query, """SELECT code, name_en, name_mr, default_priority
                                                    FROM dbo.complaint_category WHERE active = 1 ORDER BY name_en""")
    priorities = await run_in_threadpool(query, 'SELECT code, name_en FROM dbo.priority ORDER BY code')
    place = await run_in_threadpool(query, 'SELECT TOP 1 state FROM dbo.constituency WHERE active = 1')
    state = place[0]['state'] if place and place[0]['state'] else 'India'
    text, _ = await run_in_threadpool(redact, body.description)
    listing = '\n'.join(f"- {c['code']}: {c['name_en']}" + (f" / {c['name_mr']}" if c['name_mr'] else '')
                        for c in categories)
    system = f"""You sort citizen complaints for an MLA's office in {state}. Complaints may be in Marathi,
Hindi, English, or Marathi typed in English letters.

Categories:
{listing}

Priorities: {', '.join(p['code'] for p in priorities)}. CRITICAL only for danger to life or health, or a whole
village without water or power; HIGH for many people affected or an urgent deadline; LOW for routine requests.

confidence: how sure you are of the category, from 0 (a guess) to 1 (certain).

Reply with JSON only, no other text:
{{"category": "<one code from the list>", "priority": "<one priority code>",
  "summary": "<one short English sentence: what, where, since when>", "confidence": <0 to 1>}}"""
    answer, provider, reply = await _ask(providers, system, text, max_tokens=200, temperature=0.1)
    data = _json_object(answer)
    codes = {c['code']: c for c in categories}
    category = data.get('category') if data.get('category') in codes else None
    priority = data.get('priority') if data.get('priority') in {p['code'] for p in priorities} else None
    if category and not priority:
        priority = codes[category]['default_priority']
    try:
        confidence = min(max(float(data.get('confidence')), 0.0), 1.0) if category else None
    except (TypeError, ValueError):
        confidence = None
    suggestion = {'category': category, 'priority': priority, 'summary': str(data.get('summary') or '')[:300] or None}
    await run_in_threadpool(_record, user, request, 'complaint', 'new', 'suggest category', provider)
    suggestion_id = await run_in_threadpool(ai_suggestions.record, 'COMPLAINT_TRIAGE', 'complaint', 'new', reply,
                                            suggestion, user, confidence)
    return {**suggestion, 'confidence': confidence, 'suggestionId': suggestion_id,
            'provider': provider.name, 'private': provider.private}


# ------------------------------------------------------------------ complaint: reply

class ReplyIn(BaseModel):
    language: Language = 'mr'


@router.post('/complaint/{ticket}/reply')
async def complaint_reply(ticket: str, body: ReplyIn, request: Request,
                          user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    """A short message telling the citizen where their complaint stands. The citizen is not named."""
    await run_in_threadpool(_complaint_id, ticket, user)
    providers = _citizen_providers()
    row = await run_in_threadpool(query_one, """
        SELECT v.ticket_no, v.category_name, v.status_name, v.is_open, v.place_name, v.department_name,
               DATEADD(MINUTE, 330, v.due_at) AS due_local, c.resolution_remarks, c.description,
               (SELECT TOP 1 e.note FROM dbo.complaint_event e
                WHERE e.complaint_id = c.complaint_id AND e.note IS NOT NULL
                ORDER BY e.created_at DESC, e.event_id DESC) AS last_note
        FROM dbo.vw_complaint_list v JOIN dbo.complaint c ON c.complaint_id = v.complaint_id
        WHERE v.ticket_no = ?""", ticket)
    facts = {
        'Ticket': row['ticket_no'], 'Issue': row['category_name'], 'Village or ward': row['place_name'],
        'Government office handling it': row['department_name'], 'Current status': row['status_name'],
        'Still open': 'yes' if row['is_open'] else 'no',
        'Due by': row['due_local'][:10] if row['due_local'] and row['is_open'] else None,
        'Complaint (short)': (row['description'] or '')[:400],
        'Latest office note': row['last_note'], 'Resolution remarks': row['resolution_remarks'],
    }
    facts_text, _ = await run_in_threadpool(redact, '\n'.join(f'{k}: {v}' for k, v in facts.items() if v))
    system = f"""You write short update messages from an MLA's office ({await run_in_threadpool(_constituency)})
to a citizen about their complaint, to send by SMS or WhatsApp.
- Write in {LANGUAGE_NAME[body.language]}. Polite and plain. At most 5 short lines.
- Start with a greeting without a name. Mention the ticket number. Say what is happening using only the facts
  given. Do not promise dates, money or outcomes that are not in the facts.
- End with: "- आमदार कार्यालय" in Marathi or Hindi, "- MLA Office" in English.
- Reply with the message only.
{GROUND_RULES}"""
    answer, provider, reply = await _ask(providers, system, facts_text, max_tokens=300)
    await run_in_threadpool(_record, user, request, 'complaint', ticket, 'draft citizen reply', provider)
    suggestion_id = await run_in_threadpool(ai_suggestions.record, 'CITIZEN_REPLY', 'complaint', ticket, reply,
                                            {'text': answer, 'language': body.language}, user)
    return {'text': answer, 'suggestionId': suggestion_id, 'provider': provider.name, 'private': provider.private}


# ------------------------------------------------------------------ event: message

class EventMessageIn(BaseModel):
    kind: Literal['wishes', 'thanks'] = 'wishes'
    language: Language = 'mr'


@router.post('/event/{event_id}/message')
async def event_message(event_id: int, body: EventMessageIn, request: Request,
                        user: CurrentUser = Depends(require('events.view'))) -> dict:
    """Wishes for the occasion, or thanks for the invitation. The inviter's name never leaves the office: the
    model writes a placeholder, filled in here."""
    from app.api.routes.events import _scope
    scope, params = _scope(user)
    row = await run_in_threadpool(query_one, f"""
        SELECT e.event_id, t.name_en AS type_name, e.status, e.inviter_name, g.name_en AS place,
               FORMAT(DATEADD(MINUTE, 330, e.starts_at), 'dddd d MMMM yyyy') AS day,
               CAST(CASE WHEN e.starts_at < SYSUTCDATETIME() THEN 1 ELSE 0 END AS BIT) AS past
        FROM dbo.event e JOIN dbo.event_type t ON t.code = e.event_type
        LEFT JOIN dbo.geo_node g ON g.code = e.geo_code
        WHERE e.event_id = ?{scope}""", event_id, *params)
    if row is None:
        raise not_found(f'Event {event_id} not found')
    task = ('Write a warm message of good wishes for the occasion (for a condolence visit: a respectful message '
            'of condolence instead). Do not say whether the MLA will attend or attended.'
            if body.kind == 'wishes' else
            'Write a short message thanking them for the invitation' +
            (', saying the MLA will attend.' if row['status'] in ('ACCEPTED', 'ATTENDED') else
             ', regretting politely that the MLA cannot attend.' if row['status'] == 'DECLINED' else '.'))
    when = 'already took place' if row['past'] else 'is coming up'
    facts = (f"Occasion: {row['type_name']}\nDate: {row['day']} (it {when})"
             + (f"\nPlace: {row['place']}" if row['place'] else ''))
    system = f"""You write personal messages from an MLA ({await run_in_threadpool(_constituency)}) to people who
invited the MLA to an occasion, to send by WhatsApp.
- {task}
- Write in {LANGUAGE_NAME[body.language]}. At most 4 short lines. Warm, respectful, no politics, no promises.
- Address the person exactly as {NAME_SLOT} (keep these characters, they are replaced with the real name).
- End with "- आमदार" in Marathi or Hindi, "- MLA" in English.
- Reply with the message only."""
    answer, provider, reply = await _ask(get_settings().providers, system, facts, max_tokens=250, temperature=0.6)
    name = row['inviter_name'] or ''
    text = answer.replace(NAME_SLOT, name) if name else answer.replace(NAME_SLOT, '').replace(' ,', ',')
    await run_in_threadpool(_record, user, request, 'event', str(event_id), f'draft {body.kind} message', provider)
    # Stored with the name slot: the inviter's name stays out of the suggestions table
    suggestion_id = await run_in_threadpool(ai_suggestions.record, 'EVENT_MESSAGE', 'event', str(event_id), reply,
                                            {'text': answer, 'kind': body.kind, 'language': body.language}, user)
    return {'text': text, 'suggestionId': suggestion_id, 'provider': provider.name, 'private': provider.private}


# ------------------------------------------------------------------ dashboard briefing

# Given to the model as they are: a small model does not reliably translate headings
BRIEFING_HEADINGS = {
    'en': ('Needs attention now', 'Trends', 'Suggested actions this week'),
    'mr': ('आत्ता लक्ष देण्याजोगे', 'कल', 'या आठवड्यासाठी सुचवलेली कामे'),
    'hi': ('अभी ध्यान देने योग्य', 'रुझान', 'इस सप्ताह के लिए सुझाए गए काम'),
}


class BriefingIn(BaseModel):
    language: Language = 'en'
    ward: str | None = None


def _briefing_facts(user: CurrentUser, ward: str | None) -> str:
    """Counts only: no complaint text, no names."""
    totals = summary(ward, user)
    area, params = area_clause(user, ward)
    wards = query(f"""SELECT TOP 5 MAX(ward_name) AS name,
                             SUM(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) AS open_n,
                             SUM(CASE WHEN is_overdue = 1 THEN 1 ELSE 0 END) AS overdue_n
                      FROM dbo.vw_complaint_list WHERE ward_code IS NOT NULL{area}
                      GROUP BY ward_code HAVING SUM(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) > 0
                      ORDER BY open_n DESC, overdue_n DESC""", *params)
    categories = query(f"""SELECT TOP 6 MAX(category_name) AS name, COUNT(*) AS received,
                                  SUM(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) AS open_n
                           FROM dbo.vw_complaint_list
                           WHERE received_at >= DATEADD(DAY, -30, SYSUTCDATETIME()){area}
                           GROUP BY category_code ORDER BY received DESC""", *params)
    alert_scope, alert_params = scope_clause(user, ward)
    alerts = query(f"""SELECT TOP 8 a.severity, a.title FROM dbo.alert a
                       LEFT JOIN dbo.complaint c ON c.complaint_id = a.complaint_id
                       WHERE a.resolved_at IS NULL{alert_scope}
                       ORDER BY CASE a.severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,
                                a.raised_at DESC""", *alert_params)
    lines = [
        f"Area: {totals['areaName'] or 'whole constituency'}" + (f' (ward {ward})' if ward else ''),
        f"Today: {totals['today']}",
        f"Complaints: {totals['totalComplaints']} in all, {totals['openComplaints']} open, "
        f"{totals['overdueComplaints']} overdue, {totals['newToday']} new today, "
        f"{totals['receivedLast7Days']} received in the last 7 days, {totals['resolvedThisWeek']} resolved this week.",
        f"Alerts: {totals['openAlerts']} open, {totals['unseenAlerts']} not yet seen.",
        'Wards with most open complaints: ' + ('; '.join(
            f"{w['name']} {w['open_n']} open ({w['overdue_n']} overdue)" for w in wards) or 'none'),
        'Complaints in the last 30 days by issue: ' + ('; '.join(
            f"{c['name']} {c['received']} ({c['open_n']} still open)" for c in categories) or 'none'),
        'Open alerts: ' + ('; '.join(f"[{a['severity']}] {a['title']}" for a in alerts) or 'none'),
    ]
    if user.can('events.view') and not ward:
        upcoming = query("""SELECT COUNT(*) AS n,
                                   SUM(CASE WHEN status = 'INVITED' THEN 1 ELSE 0 END) AS pending
                            FROM dbo.event WHERE status IN ('INVITED', 'ACCEPTED')
                              AND starts_at >= SYSUTCDATETIME()
                              AND starts_at < DATEADD(DAY, 7, SYSUTCDATETIME())""")[0]
        lines.append(f"Events in the next 7 days: {upcoming['n'] or 0} "
                     f"({upcoming['pending'] or 0} invitations still awaiting a reply).")
    return '\n'.join(lines)


@router.post('/briefing')
async def briefing(body: BriefingIn, request: Request,
                   user: CurrentUser = Depends(require('grievances.view'))) -> dict:
    """A short "what needs attention" note for the MLA, written from the dashboard figures."""
    facts = await run_in_threadpool(_briefing_facts, user, body.ward)
    system = f"""You brief an MLA ({await run_in_threadpool(_constituency)}) on their office's complaint work.
Write in {LANGUAGE_NAME[body.language]} only, in Markdown, under exactly these three headings, copied as they
are, with no title above them:
{chr(10).join('## ' + h for h in BRIEFING_HEADINGS[body.language])}
- 3 to 5 short bullets per heading. Use only the figures given; name wards and issues with their numbers.
- Actions must be practical for the office (follow up with an office, visit a ward, call a meeting).
- If there is little data, say so in one line instead of padding.
{GROUND_RULES}"""
    answer, provider, reply = await _ask(get_settings().providers, system, facts, max_tokens=700)
    await run_in_threadpool(_record, user, request, 'dashboard', body.ward or 'all', 'briefing', provider)
    suggestion_id = await run_in_threadpool(ai_suggestions.record, 'BRIEFING', 'dashboard', body.ward or 'all',
                                            reply, {'text': answer, 'language': body.language}, user)
    return {'text': answer, 'suggestionId': suggestion_id, 'provider': provider.name, 'private': provider.private,
            'generatedAt': query_one('SELECT SYSUTCDATETIME() AS t')['t']}


# ------------------------------------------------------------------ suggestions queue (P04)

class DecisionIn(BaseModel):
    outcome: ai_suggestions.Outcome
    text: str | None = Field(default=None, max_length=8000, description='The text that was used (accepted or edited)')


@router.post('/suggestions/{suggestion_id}/decision')
def decision(suggestion_id: int, body: DecisionIn, request: Request,
             user: CurrentUser = Depends(require_any('grievances.view', 'events.view'))) -> dict:
    """What staff did with an AI suggestion: used it as it was, used it after editing, or did not use it."""
    return ai_suggestions.decide(suggestion_id, body.outcome, body.text, user, request)


@router.get('/suggestions/stats')
def suggestion_stats(days: int = 30, user: CurrentUser = Depends(require_any('users.manage', 'reports.view'))) -> dict:
    """How often staff accept, edit or reject AI suggestions, per task and model, and what they cost."""
    return {'days': days, 'rows': ai_suggestions.stats(min(max(days, 1), 366))}
