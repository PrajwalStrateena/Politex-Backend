"""
Reference lists the web app needs before it draws anything, read from the database (no copies in the app's code).

GET /api/reference          signed-in: geography levels and which may sit under which, permissions, cadre
                            designations, and the constituency (name, number, Lok Sabha seat, map centre)
GET /api/public/profile     no sign-in: the constituency's public name and size, for the sign-in page
GET /api/public/processors  no sign-in: who processes citizens' data for the office and where (P03)
"""

from fastapi import APIRouter, Depends

from app.core.auth import CurrentUser, current_user
from app.core.db import query, query_one

router = APIRouter(tags=['reference'])


def constituency_profile() -> dict | None:
    """The one constituency this installation serves, as stored in dbo.constituency."""
    row = query_one("""SELECT TOP 1 code, ac_number AS acNumber, name_en AS name, name_mr AS nameMr,
                              district_en AS district, state, lok_sabha AS lokSabha, mla_name AS mlaName
                       FROM dbo.constituency WHERE active = 1""")
    if row is None:
        return None
    counts = query_one("""SELECT SUM(CASE WHEN level_code = 'village' THEN 1 ELSE 0 END) AS villages,
                                 SUM(CASE WHEN level_code = 'ulb' THEN 1 ELSE 0 END) AS councils,
                                 SUM(CASE WHEN level_code = 'booth' THEN 1 ELSE 0 END) AS booths
                          FROM dbo.geo_node WHERE active = 1""")
    # Map centre: the headquarters town if it is placed, else the middle of the placed places
    centre = query_one("""SELECT TOP 1 CAST(latitude AS FLOAT) AS lat, CAST(longitude AS FLOAT) AS lon
                          FROM dbo.geo_node WHERE level_code = 'ulb' AND latitude IS NOT NULL""") or \
        query_one("""SELECT CAST(AVG(latitude) AS FLOAT) AS lat, CAST(AVG(longitude) AS FLOAT) AS lon
                     FROM dbo.geo_node WHERE latitude IS NOT NULL""")
    return {**row, **{k: v or 0 for k, v in counts.items()},
            'centre': centre if centre and centre['lat'] is not None else None}


@router.get('/public/profile')
def public_profile() -> dict:
    """Public facts only (name, number, district, how many villages); nothing about complaints or people."""
    p = constituency_profile()
    if p is None:
        return {'name': None}
    return {k: p[k] for k in ('acNumber', 'name', 'nameMr', 'district', 'state', 'lokSabha', 'villages',
                              'councils')}


@router.get('/public/processors')
def public_processors() -> dict:
    """What a citizen is told: the companies that help run the system, for what, and where."""
    from app.services import processors
    return {'items': processors.public_list()}


@router.get('/reference')
def reference(user: CurrentUser = Depends(current_user)) -> dict:
    children: dict[str, list[str]] = {}
    for r in query('SELECT parent_level AS p, child_level AS c FROM dbo.geo_level_child'):
        children.setdefault(r['p'], []).append(r['c'])
    levels = [{**r, 'isWard': bool(r['isWard']), 'children': children.get(r['code'], [])}
              for r in query('SELECT code, label, sort_order AS sortOrder, is_ward AS isWard FROM dbo.geo_level '
                             'ORDER BY sort_order, code')]
    return {
        'geoLevels': levels,
        'permissions': query('SELECT code, description FROM dbo.permission ORDER BY code'),
        'cadreDesignations': query('SELECT name_en AS name, name_mr AS nameMr FROM dbo.cadre_designation '
                                   'WHERE active = 1 ORDER BY sort_order'),
        'constituency': constituency_profile(),
    }
