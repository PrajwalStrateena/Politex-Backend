"""
Constituency profile and election data (read-only).

GET /api/constituency               profile, current MLA and MP, census figures, sources
GET /api/elections?type=AC|PC       every election with its winner and runner-up
GET /api/elections/{id}             one election with all candidates
GET /api/representatives?office=    MLAs (Sangamner) and MPs (Shirdi) by year
GET /api/lok-sabha/segments         the assembly segments of Shirdi Lok Sabha
"""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from app.core.db import query, query_one

router = APIRouter(tags=['constituency'])


def _sources() -> dict[int, dict]:
    rows = query('SELECT source_id AS id, title, publisher, url, retrieved_on AS retrievedOn, notes FROM dbo.data_source')
    return {r['id']: r for r in rows}


def _representative(office: str) -> dict | None:
    return query_one(
        """SELECT TOP 1 r.full_name AS name, r.party_code AS party, p.name_en AS partyName,
                  r.election_year AS electedIn, r.notes
           FROM dbo.representative r JOIN dbo.party p ON p.code = r.party_code
           WHERE r.office = ? AND r.is_current = 1""",
        office,
    )


@router.get('/constituency')
def constituency() -> dict:
    row = query_one(
        """SELECT code, ac_number AS acNumber, name_en, name_hi, name_mr, district_en AS district,
                  district_mr AS districtMr, lok_sabha AS lokSabha, state, reservation
           FROM dbo.constituency"""
    )
    if row is None:
        raise HTTPException(status_code=404, detail='The constituency profile has not been loaded.')
    name = {'en': row.pop('name_en'), 'hi': row.pop('name_hi'), 'mr': row.pop('name_mr')}
    sources = _sources()
    facts = query(
        """SELECT fact_key AS [key], label, area, value_num AS value, value_text AS text, unit,
                  as_of_year AS year, source_id AS sourceId
           FROM dbo.constituency_fact ORDER BY sort_order"""
    )
    area = query_one("SELECT notes FROM dbo.data_source WHERE source_id = 1")
    return {
        **row,
        'name': name,
        'mla': _representative('MLA'),
        'mp': _representative('MP'),
        'areaCovered': area['notes'] if area else None,
        'facts': facts,
        'sources': list(sources.values()),
    }


_ELECTION_SQL = """
SELECT e.election_id AS id, e.election_type AS type, e.constituency_no AS constituencyNo,
       e.constituency_name AS constituency, e.reservation, e.year,
       e.registered_electors AS electors, e.votes_polled AS votesPolled, e.valid_votes AS validVotes,
       e.turnout_pct AS turnout, e.margin, e.seats, e.notes, e.source_id AS sourceId
FROM dbo.election e
"""

_CANDIDATES_SQL = """
SELECT c.election_id AS electionId, c.position, c.candidate_name AS name, c.party_code AS party,
       p.name_en AS partyName, c.votes, c.reported_pct AS reportedShare, c.is_winner AS isWinner
FROM dbo.election_candidate c JOIN dbo.party p ON p.code = c.party_code
"""


def _with_shares(election: dict, candidates: list[dict]) -> list[dict]:
    """Share of valid votes, or the share the source published when it gives no valid-vote total."""
    total = election['validVotes']
    out = []
    for c in candidates:
        reported = c.pop('reportedShare')
        out.append({**c, 'share': round(c['votes'] * 100 / total, 2) if total else reported})
    return out


@router.get('/elections')
def elections(type: Literal['AC', 'PC'] | None = Query(default=None)) -> list[dict]:
    where = ' WHERE e.election_type = ?' if type else ''
    rows = query(_ELECTION_SQL + where + ' ORDER BY e.year DESC, e.election_type', *([type] if type else []))
    candidates = query(_CANDIDATES_SQL + ' ORDER BY c.election_id, c.position')
    by_election: dict[int, list[dict]] = {}
    for c in candidates:
        by_election.setdefault(c.pop('electionId'), []).append(c)
    out = []
    for e in rows:
        listed = _with_shares(e, by_election.get(e['id'], []))
        real = [c for c in listed if c['party'] != 'NOTA']
        out.append({**e, 'winners': [c for c in listed if c['isWinner']],
                    'runnerUp': real[e['seats']] if len(real) > e['seats'] else None})
    return out


@router.get('/elections/{election_id}')
def election(election_id: int) -> dict:
    row = query_one(_ELECTION_SQL + ' WHERE e.election_id = ?', election_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f'Election {election_id} not found.')
    listed = _with_shares(row, query(_CANDIDATES_SQL + ' WHERE c.election_id = ? ORDER BY c.position', election_id))
    for c in listed:
        c.pop('electionId')
    others = (row['validVotes'] - sum(c['votes'] for c in listed)) if row['validVotes'] else None
    return {**row, 'candidates': listed, 'otherVotes': others or None, 'source': _sources().get(row['sourceId'])}


@router.get('/representatives')
def representatives(office: Literal['MLA', 'MP'] | None = Query(default=None)) -> list[dict]:
    where = ' WHERE r.office = ?' if office else ''
    return query(
        """SELECT r.office, r.constituency_name AS constituency, r.election_year AS year, r.full_name AS name,
                  r.party_code AS party, p.name_en AS partyName, r.is_current AS isCurrent, r.notes
           FROM dbo.representative r JOIN dbo.party p ON p.code = r.party_code"""
        + where + ' ORDER BY r.office, r.election_year DESC',
        *([office] if office else []),
    )


@router.get('/lok-sabha/segments')
def lok_sabha_segments() -> list[dict]:
    return query(
        """SELECT s.pc_name AS pc, s.ac_no AS acNumber, s.ac_name AS name, s.reservation,
                  s.mla_name AS mla, s.party_code AS party, p.name_en AS partyName
           FROM dbo.pc_segment s LEFT JOIN dbo.party p ON p.code = s.party_code
           ORDER BY s.ac_no"""
    )
