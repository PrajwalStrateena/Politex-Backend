"""
Proof that the purpose wall (migration 026, app/core/purpose.py) holds in the current office's database.

  python -m app.cli check-purpose-wall          (add --tenant CODE in a multi-office installation)

1. As politex_casework: every campaign / election table is refused, complaints and shared reference data are read.
2. As politex_campaign: every complaint table and view is refused, campaign data and reference data are read.
3. A query joining complaints with families is refused under both users.
4. No view, procedure or function reads both sides: ownership chaining would let it through the DENYs.
"""

import pyodbc

from app.core.db import connect
from app.core.purpose import use_purpose

CASEWORK_ONLY = ['dbo.complaint', 'dbo.complaint_event', 'dbo.complaint_attachment', 'dbo.alert', 'dbo.work_record',
                 'dbo.scheme_work',
                 'dbo.event', 'dbo.import_batch', 'dbo.import_row', 'dbo.notification', 'dbo.expense',
                 'dbo.vw_complaint_list', 'dbo.vw_dashboard_summary', 'dbo.vw_ward_stats', 'dbo.vw_category_stats',
                 'dbo.vw_department_stats', 'dbo.vw_complaint_daily', 'dbo.vw_super_data']
CAMPAIGN_ONLY = ['campaign.elector', 'campaign.family', 'campaign.part_village', 'campaign.village_gan',
                 'campaign.part_prabhag', 'dbo.election',
                 'dbo.election_candidate', 'dbo.representative', 'dbo.pc_segment', 'dbo.booth_result',
                 'dbo.booth_candidate_votes', 'dbo.vw_election_result', 'dbo.doc_batch', 'dbo.doc_page',
                 'dbo.doc_record']
SHARED = ['dbo.geo_node', 'dbo.app_user', 'dbo.constituency', 'dbo.app_setting', 'dbo.audit_log']
JOIN = 'SELECT TOP 0 c.complaint_id FROM dbo.complaint c JOIN campaign.family f ON f.geo_code = c.geo_code'
PERMISSION_DENIED = 229


def _readable(sql: str) -> bool | str:
    """True if the query runs, False if SQL Server refuses it for permission, the error text otherwise."""
    try:
        with connect() as conn:
            conn.cursor().execute(sql).fetchall()
        return True
    except pyodbc.Error as error:
        return False if f'({PERMISSION_DENIED})' in ' '.join(map(str, error.args)) else str(error)


def _existing(objects: list[str]) -> list[str]:
    with connect() as conn:
        cur = conn.cursor()
        return [o for o in objects if cur.execute('SELECT OBJECT_ID(?)', o).fetchone()[0] is not None]


def run() -> list[tuple[bool, str]]:
    results: list[tuple[bool, str]] = []
    casework_only, campaign_only, shared = _existing(CASEWORK_ONLY), _existing(CAMPAIGN_ONLY), _existing(SHARED)

    def check(purpose: str, obj: str, want: bool) -> None:
        got = _readable(f'SELECT TOP 0 * FROM {obj}')
        ok = got is want
        what = 'reads' if want else 'is refused'
        results.append((ok, f'{purpose}: {obj} {what}' + ('' if ok else f' (got: {got})')))

    for purpose, own, other in (('casework', casework_only, campaign_only), ('campaign', campaign_only, casework_only)):
        with use_purpose(purpose):
            for obj in other:
                check(purpose, obj, False)
            for obj in own + shared:
                check(purpose, obj, True)
            got = _readable(JOIN)
            results.append((got is False, f'{purpose}: complaints joined with families is refused'
                            + ('' if got is False else f' (got: {got})')))

    # Ownership chaining: a dbo-owned view reading both sides would be readable through its own permission
    with connect() as conn:
        rows = conn.cursor().execute("""
            SELECT OBJECT_SCHEMA_NAME(d.referencing_id) + '.' + OBJECT_NAME(d.referencing_id) AS module,
                   ISNULL(d.referenced_schema_name, 'dbo') + '.' + d.referenced_entity_name AS used
            FROM sys.sql_expression_dependencies d WHERE d.referencing_id IS NOT NULL""").fetchall()
    uses: dict[str, set[str]] = {}
    for module, used in rows:
        uses.setdefault(module, set()).add(used.lower())
    a, b = {o.lower() for o in CASEWORK_ONLY}, {o.lower() for o in CAMPAIGN_ONLY} | {'campaign.family_first_load_backup'}
    both = sorted(m for m, used in uses.items() if used & a and used & b)
    results.append((not both, 'no view, procedure or function reads both sides'
                    + ('' if not both else ': ' + ', '.join(both))))
    return results
