"""
Expenses: money spent on an event or an election, and money handed over to someone for it (migration 024).

GET    /api/expenses/meta      events to choose from (last 6 months and the next one), election names used so far
GET    /api/expenses/summary   totals spent and handed over, per event and per election (same filters as the list)
GET    /api/expenses           page, pageSize, search (person, note, event, election), kind, event, election,
                               from / to (India dates)
POST   /api/expenses           add one (expenses.manage); PUT /{id} changes it; DELETE /{id} removes it

An entry is SPENT (money paid out; who was paid is optional) or HANDED_OVER (cash given to a person, e.g. a
karyakarta, to spend for it; the person is required), for one event of the calendar or one election. Every change
is in the audit log.
"""

from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, model_validator

from app.core.auth import CurrentUser, audit, require
from app.core.db import query, query_one, transaction
from app.core.errors import invalid, not_found

router = APIRouter(prefix='/expenses', tags=['expenses'])

Kind = Literal['SPENT', 'HANDED_OVER']


@router.get('/meta')
def meta(user: CurrentUser = Depends(require('expenses.view'))) -> dict:
    return {
        'events': query("""SELECT event_id AS value, title AS label, CAST(starts_at AS DATE) AS date
                           FROM dbo.event WHERE starts_at >= DATEADD(MONTH, -6, SYSUTCDATETIME())
                             AND starts_at <= DATEADD(MONTH, 1, SYSUTCDATETIME()) AND status <> 'DECLINED'
                           ORDER BY starts_at DESC"""),
        'elections': [r['name'] for r in query(
            """SELECT election_name AS name FROM dbo.expense WHERE election_name IS NOT NULL
               GROUP BY election_name ORDER BY MAX(spent_on) DESC""")],
    }


def _where(request: Request, search: str | None, kind: Kind | None, event: int | None,
           election: str | None) -> tuple[str, list]:
    where, params = ['1 = 1'], []
    if search and search.strip():
        needle = f'%{search.strip()}%'
        where.append('(x.person LIKE ? OR x.note LIKE ? OR ev.title LIKE ? OR x.election_name LIKE ?)')
        params += [needle] * 4
    if kind:
        where.append('x.kind = ?')
        params.append(kind)
    if event is not None:
        where.append('x.event_id = ?')
        params.append(event)
    if election:
        where.append('x.election_name = ?')
        params.append(election)
    try:
        if date_from := request.query_params.get('from'):
            where.append('x.spent_on >= ?')
            params.append(date.fromisoformat(date_from))
        if date_to := request.query_params.get('to'):
            where.append('x.spent_on <= ?')
            params.append(date.fromisoformat(date_to))
    except ValueError:
        raise invalid('Dates must be YYYY-MM-DD')
    return ' AND '.join(where), params


_FROM = 'FROM dbo.expense x LEFT JOIN dbo.event ev ON ev.event_id = x.event_id'
_TOTALS = """ISNULL(SUM(CASE WHEN x.kind = 'SPENT' THEN x.amount END), 0) AS spent,
             ISNULL(SUM(CASE WHEN x.kind = 'HANDED_OVER' THEN x.amount END), 0) AS handedOver,
             ISNULL(SUM(x.amount), 0) AS total, COUNT(*) AS entries"""


@router.get('/summary')
def summary(request: Request, search: str | None = None, kind: Kind | None = None, event: int | None = None,
            election: str | None = None, user: CurrentUser = Depends(require('expenses.view'))) -> dict:
    clause, params = _where(request, search, kind, event, election)
    totals = query_one(f'SELECT {_TOTALS} {_FROM} WHERE {clause}', *params)
    by_event = query(f"""SELECT ev.event_id AS id, ev.title AS name, CAST(ev.starts_at AS DATE) AS date, {_TOTALS}
                         {_FROM} WHERE {clause} AND x.event_id IS NOT NULL
                         GROUP BY ev.event_id, ev.title, ev.starts_at ORDER BY total DESC""", *params)
    by_election = query(f"""SELECT x.election_name AS name, MAX(x.spent_on) AS date, {_TOTALS}
                            {_FROM} WHERE {clause} AND x.election_name IS NOT NULL
                            GROUP BY x.election_name ORDER BY total DESC""", *params)
    return {**totals, 'byEvent': by_event, 'byElection': by_election}


@router.get('')
def list_expenses(request: Request, page: int = 0, pageSize: int = 50, search: str | None = None,
                  kind: Kind | None = None, event: int | None = None, election: str | None = None,
                  user: CurrentUser = Depends(require('expenses.view'))) -> dict:
    clause, params = _where(request, search, kind, event, election)
    page, pageSize = max(page, 0), min(max(pageSize, 1), 200)
    total = query_one(f'SELECT COUNT(*) AS n {_FROM} WHERE {clause}', *params)['n']
    rows = query(f"""SELECT x.expense_id AS id, x.kind, x.event_id AS eventId, ev.title AS eventTitle,
                            CAST(ev.starts_at AS DATE) AS eventDate, x.election_name AS election, x.amount,
                            x.spent_on AS date, x.person, x.note, u.full_name AS enteredBy, x.created_at AS enteredAt
                     {_FROM} LEFT JOIN dbo.app_user u ON u.code = x.created_by
                     WHERE {clause}
                     ORDER BY x.spent_on DESC, x.expense_id DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY""",
                 *params, page * pageSize, pageSize)
    return {'items': rows, 'page': page, 'pageSize': pageSize, 'total': total}


class ExpenseIn(BaseModel):
    kind: Kind
    eventId: int | None = None
    election: str | None = Field(default=None, max_length=100)
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    date: date
    person: str | None = Field(default=None, max_length=150)
    note: str | None = Field(default=None, max_length=300)

    @model_validator(mode='after')
    def _check(self) -> 'ExpenseIn':
        self.election = (self.election or '').strip() or None
        self.person = (self.person or '').strip() or None
        self.note = (self.note or '').strip() or None
        if (self.eventId is None) == (self.election is None):
            raise ValueError('Choose an event or an election')
        if self.kind == 'HANDED_OVER' and not self.person:
            raise ValueError('Say who the money was handed over to')
        return self


def _values(body: ExpenseIn) -> tuple:
    if body.eventId is not None and not query_one('SELECT 1 AS ok FROM dbo.event WHERE event_id = ?', body.eventId):
        raise invalid('Choose an event from the list', [{'field': 'eventId', 'message': 'Unknown event'}])
    if body.date > date.today():
        raise invalid('The date cannot be in the future', [{'field': 'date', 'message': 'Future date'}])
    return body.kind, body.eventId, body.election, body.amount, body.date, body.person, body.note


def _describe(body: ExpenseIn) -> str:
    what = 'handed over to ' + body.person if body.kind == 'HANDED_OVER' else 'spent'
    return f'{body.amount} {what} for ' + (f'event {body.eventId}' if body.eventId else body.election)


def _exists(expense_id: int) -> None:
    if not query_one('SELECT 1 AS ok FROM dbo.expense WHERE expense_id = ?', expense_id):
        raise not_found(f'Expense {expense_id} not found')


@router.post('', status_code=201)
def create_expense(body: ExpenseIn, request: Request, user: CurrentUser = Depends(require('expenses.manage'))) -> dict:
    values = _values(body)
    with transaction() as cur:
        cur.execute("""INSERT INTO dbo.expense (kind, event_id, election_name, amount, spent_on, person, note, created_by)
                       OUTPUT INSERTED.expense_id VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", *values, user.code)
        expense_id = cur.fetchone()[0]
        audit('INSERT', 'expense', str(expense_id), user.code, request, _describe(body), cur=cur)
    return {'id': expense_id}


@router.put('/{expense_id:int}')
def update_expense(expense_id: int, body: ExpenseIn, request: Request,
                   user: CurrentUser = Depends(require('expenses.manage'))) -> dict:
    _exists(expense_id)
    values = _values(body)
    with transaction() as cur:
        cur.execute("""UPDATE dbo.expense SET kind = ?, event_id = ?, election_name = ?, amount = ?, spent_on = ?,
                         person = ?, note = ?, updated_at = SYSUTCDATETIME() WHERE expense_id = ?""",
                    *values, expense_id)
        audit('UPDATE', 'expense', str(expense_id), user.code, request, _describe(body), cur=cur)
    return {'id': expense_id}


@router.delete('/{expense_id:int}', status_code=204)
def delete_expense(expense_id: int, request: Request, user: CurrentUser = Depends(require('expenses.manage'))) -> None:
    _exists(expense_id)
    with transaction() as cur:
        cur.execute('DELETE FROM dbo.expense WHERE expense_id = ?', expense_id)
        audit('DELETE', 'expense', str(expense_id), user.code, request, cur=cur)
