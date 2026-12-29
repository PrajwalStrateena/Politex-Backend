"""
Data processors (P03): the companies that handle citizens' data for the office, where, and whether a written
contract is in place. The MLA is the data fiduciary; these providers are data processors (DPDP Act).

- The AI providers come from the settings (.env) as they are actually used, so the list cannot fall out of date:
  each says whether it sees complaint text and where it runs.
- Others (WhatsApp, speech-to-text, hosting, SMS) are added by the office under Administration > Privacy, kept as
  JSON in app_setting data_processors, with the contract status of every entry (AI ones included).
- public_list() is what citizens are shown with the privacy notice: names, purposes and locations, no contract
  details.
"""

import json
from datetime import date
from typing import Literal
from urllib.parse import urlparse

import pyodbc
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.db import query_one

Contract = Literal['SIGNED', 'PENDING', 'NOT_NEEDED']


class Processor(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    purpose: str = Field(min_length=2, max_length=200)
    location: str = Field(min_length=2, max_length=150)
    dataShared: str = Field(default='', max_length=200)
    contract: Contract = 'PENDING'
    signedOn: date | None = None
    notes: str | None = Field(default=None, max_length=300)


def _stored() -> list[dict]:
    row = query_one("SELECT setting_value AS v FROM dbo.app_setting WHERE setting_key = 'data_processors'")
    try:
        data = json.loads(row['v']) if row and row['v'] else []
    except json.JSONDecodeError:
        data = []
    return data if isinstance(data, list) else []


def _ai_providers() -> list[dict]:
    settings = get_settings()
    citizen = {p.name for p in settings.citizen_data_providers}
    out = []
    for p in settings.providers:
        host = urlparse(p.base_url).hostname or p.base_url
        out.append({
            'name': p.name,
            'purpose': 'AI help: drafting messages, the dashboard briefing, reading documents'
                       + (', sorting complaints' if p.name in citizen else ''),
            'location': 'This office\'s own computer: nothing leaves the office' if p.private else f'Cloud ({host})',
            'dataShared': ('Complaint text with names and numbers removed' if p.name in citizen
                           else 'No citizen details: counts and event details only'),
            'contract': 'NOT_NEEDED' if p.private else 'PENDING',
            'signedOn': None, 'notes': None, 'automatic': True,
        })
    return out


def full_list() -> list[dict]:
    """Every processor with its contract status: the AI providers in use, then the office's own entries."""
    stored = {p.get('name'): p for p in _stored()}
    out = []
    for p in _ai_providers():
        saved = stored.pop(p['name'], None)
        if saved:  # the office's contract status and notes for this provider
            p.update({k: saved.get(k) for k in ('contract', 'signedOn', 'notes') if k in saved})
        out.append(p)
    out += [{**Processor(**p).model_dump(mode='json'), 'automatic': False} for p in stored.values()
            if isinstance(p, dict) and p.get('name')]
    return out


def save(entries: list[Processor]) -> list[dict]:
    from app.core.db import transaction
    data = json.dumps([e.model_dump(mode='json') for e in entries], ensure_ascii=False)
    with transaction() as cur:
        # A long list is sent as NVARCHAR(MAX), not the legacy NTEXT a UTF-8 database refuses
        cur.setinputsizes([(pyodbc.SQL_WVARCHAR, 0, 0)])
        cur.execute("UPDATE dbo.app_setting SET setting_value = ? WHERE setting_key = 'data_processors'", data)
    return full_list()


def public_list() -> list[dict]:
    """For citizens: who, for what, where (no contract details)."""
    return [{k: p[k] for k in ('name', 'purpose', 'location', 'dataShared')} for p in full_list()]


def pending_contracts() -> list[str]:
    return [p['name'] for p in full_list() if p['contract'] == 'PENDING']
