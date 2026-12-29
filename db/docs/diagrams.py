"""
Draws the two database diagrams as PNG files with headless Chrome:

  docs/database-flow.png       how data comes in, where it is kept, and who uses it
  docs/database-relations.png  every table, grouped by area, with the links between them (from the live
                               database's foreign keys)

  python db/docs/diagrams.py   (from Politex-Backend; needs Chrome or Edge installed)
"""

import html
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

from descriptions import TABLES  # noqa: E402

from app.core.db import query  # noqa: E402

DOCS = ROOT / 'docs'
BROWSERS = [r'C:\Program Files\Google\Chrome\Application\chrome.exe',
            r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
            'google-chrome', 'chromium', 'chromium-browser', 'microsoft-edge']

AREAS = [
    ('places', 'Places', '#0f766e', ['constituency', 'geo_level', 'geo_level_child', 'geo_node', 'geo_alias',
                                     'revenue_circle', 'ac_village', 'data_source', 'constituency_fact']),
    ('users', 'Users and access', '#4338ca', ['app_user', 'role', 'role_permission', 'permission', 'auth_session',
                                              'audit_log', 'department', 'cadre', 'cadre_designation']),
    ('complaints', 'Complaints', '#b45309', ['complaint', 'complaint_category', 'complaint_status',
                                             'complaint_status_transition', 'priority', 'source_channel', 'language',
                                             'complaint_event', 'complaint_attachment', 'import_batch', 'import_row',
                                             'alert', 'alert_rule', 'text_cleaning_rule']),
    ('work', 'Work done, events, money', '#be185d', ['work_type', 'work_record', 'scheme_work', 'event',
                                                     'event_type', 'expense', 'notification', 'notification_read',
                                                     'ai_suggestion', 'app_setting', 'schema_migration']),
    ('elections', 'Elections and documents', '#1d4ed8', ['election', 'election_candidate', 'party',
                                                         'booth_result', 'booth_candidate_votes', 'representative',
                                                         'pc_segment', 'doc_batch', 'doc_page', 'doc_record']),
    ('campaign', 'Campaign data (kept apart)', '#7c2d12', ['elector', 'family', 'family_first_load_backup',
                                                           'part_village', 'village_gan', 'part_prabhag']),
]

STYLE = """
* { box-sizing: border-box; margin: 0; }
body { font-family: 'Segoe UI', 'Inter', system-ui, sans-serif; background: #f8fafc; color: #0f172a; }
h1 { font-size: 30px; font-weight: 700; } .sub { color: #475569; font-size: 15px; margin-top: 4px; }
"""


def short(text: str, limit: int = 95) -> str:
    text = text.split(': ')[0] if len(text) > limit else text
    return text if len(text) <= limit else text[:limit - 1].rsplit(' ', 1)[0] + '…'


# ---------------------------------------------------------------- relations

def relations_html() -> str:
    links = query("""SELECT OBJECT_SCHEMA_NAME(fk.parent_object_id) AS ss, OBJECT_NAME(fk.parent_object_id) AS st,
                            COL_NAME(k.parent_object_id, k.parent_column_id) AS sc,
                            OBJECT_NAME(fk.referenced_object_id) AS tt
                     FROM sys.foreign_keys fk JOIN sys.foreign_key_columns k ON k.constraint_object_id = fk.object_id""")
    schema = {r['t']: r['s'] for r in query("""SELECT TABLE_SCHEMA AS s, TABLE_NAME AS t FROM INFORMATION_SCHEMA.TABLES
                                              WHERE TABLE_TYPE = 'BASE TABLE'""")}
    # Almost every table points to a user (created_by…) and many to a place (geo_code): shown as badges, not lines
    to_user, to_place, edges = set(), set(), set()
    for r in links:
        if r['tt'] == 'app_user' and r['st'] != 'auth_session':
            to_user.add(r['st'])
        elif r['tt'] == 'geo_node' and r['st'] not in ('geo_alias', 'ac_village'):
            to_place.add(r['st'])
        elif r['st'] != r['tt']:
            edges.add((r['st'], r['tt'], r['sc']))
    colour_of = {t: colour for _, _, colour, tables in AREAS for t in tables}
    targets: dict[str, list[str]] = {}
    for s_, t_, _ in sorted(edges):
        if t_ not in targets.setdefault(s_, []):
            targets[s_].append(t_)
    columns = []
    for key, title, colour, tables in AREAS:
        boxes = []
        for t in tables:
            if t not in schema:
                continue
            note = TABLES.get(f'{schema[t]}.{t}', '')
            badges = ''.join([
                '<span class="badge user" title="has who-did-it columns">👤 user</span>' if t in to_user else '',
                '<span class="badge place" title="points to a place">📍 place</span>' if t in to_place else ''])
            linked = ''.join(f'<span class="to" style="--t:{colour_of.get(x, "#64748b")}">{x}</span>'
                             for x in targets.get(t, []))
            links_html = f'<div class="links"><span class="arr">links to →</span>{linked}</div>' if linked else ''
            big = ' big' if t in ('complaint', 'geo_node', 'app_user', 'work_record', 'elector') else ''
            boxes.append(f'<div class="box{big}" id="t-{t}" style="--c:{colour}"><div class="name">'
                         f'<span class="schema">{schema[t]}.</span>{t}</div><div class="note">'
                         f'{html.escape(short(note))}</div>{links_html}<div class="badges">{badges}</div></div>')
        wall = ' wall' if key == 'campaign' else ''
        columns.append(f'<section class="area{wall}" style="--c:{colour}"><h2>{title}</h2>{"".join(boxes)}</section>')
    data = json.dumps([[s, t, colour_of.get(s, '#64748b')] for s, t, _ in sorted(edges)])
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{STYLE}
body {{ width: 2600px; padding: 36px 40px 40px; }}
.legend {{ display: flex; gap: 22px; margin: 16px 0 26px; font-size: 14px; color: #334155; flex-wrap: wrap; }}
.legend b {{ color: #0f172a; }}
.grid {{ display: grid; grid-template-columns: repeat(6, 1fr); gap: 34px; position: relative; }}
.area {{ background: #fff; border: 1px solid #e2e8f0; border-top: 5px solid var(--c); border-radius: 14px;
         padding: 14px; display: flex; flex-direction: column; gap: 12px; position: relative; z-index: 1;
         box-shadow: 0 1px 3px rgba(15,23,42,.06); }}
.area.wall {{ outline: 3px dashed #dc2626; outline-offset: 8px; }}
.area h2 {{ font-size: 17px; color: var(--c); margin-bottom: 2px; }}
.box {{ border: 1.5px solid color-mix(in srgb, var(--c) 45%, white); border-radius: 10px; padding: 9px 11px;
        background: color-mix(in srgb, var(--c) 5%, white); position: relative; z-index: 2; }}
.box.big {{ border-width: 2.5px; background: color-mix(in srgb, var(--c) 12%, white); }}
.name {{ font: 600 14.5px ui-monospace, 'Cascadia Code', Consolas, monospace; }}
.schema {{ color: #94a3b8; font-weight: 400; }}
.note {{ font-size: 12.5px; color: #475569; margin-top: 3px; line-height: 1.35; }}
.badges {{ display: flex; gap: 5px; margin-top: 5px; }} .badges:empty {{ display: none; }}
.badge {{ font-size: 11px; padding: 1px 7px; border-radius: 99px; background: #eef2ff; color: #3730a3; }}
.badge.place {{ background: #ccfbf1; color: #115e59; }}
svg {{ position: absolute; inset: 0; pointer-events: none; z-index: 5; overflow: visible; }}
.links {{ display: flex; flex-wrap: wrap; gap: 4px; margin-top: 6px; align-items: center; }}
.arr {{ font-size: 11px; color: #64748b; }}
.to {{ font: 500 11px ui-monospace, Consolas, monospace; padding: 1px 6px; border-radius: 5px;
       background: color-mix(in srgb, var(--t) 12%, white); color: var(--t);
       border: 1px solid color-mix(in srgb, var(--t) 35%, white); }}
.walllabel {{ position: absolute; right: 6px; top: -32px; font-size: 13px; font-weight: 600; color: #dc2626; }}
</style></head><body>
<h1>Politex database: tables and how they link</h1>
<div class="sub">One database per office · {len(schema)} tables in 6 areas · each line is a link (foreign key):
 the arrow points to the table being referred to, and each box lists the tables it links to</div>
<div class="legend"><span><b>👤 user</b> = has who-did-it columns linking to <code>app_user</code></span>
<span><b>📍 place</b> = links to a place in <code>geo_node</code></span>
<span><b>Thick border</b> = main table of the area</span>
<span style="color:#dc2626"><b>Red dashed</b> = campaign data, walled off from complaint data</span></div>
<div class="grid" id="grid">{''.join(columns)}<svg id="lines"></svg></div>
<script>
const edges = {data};
const grid = document.getElementById('grid'), svg = document.getElementById('lines');
const g = grid.getBoundingClientRect();
svg.setAttribute('width', g.width); svg.setAttribute('height', g.height);
svg.innerHTML = '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
  + 'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#64748b"/></marker></defs>';
for (const [from, to, colour] of edges) {{
  const a = document.getElementById('t-' + from), b = document.getElementById('t-' + to);
  if (!a || !b) continue;
  const r1 = a.getBoundingClientRect(), r2 = b.getBoundingClientRect();
  const sameColumn = Math.abs(r1.left - r2.left) < 5;
  let x1, y1, x2, y2, d;
  if (sameColumn) {{
    x1 = r1.right - g.left; y1 = r1.top + r1.height / 2 - g.top;
    x2 = r2.right - g.left; y2 = r2.top + r2.height / 2 - g.top;
    const bend = 26 + Math.min(60, Math.abs(y2 - y1) / 8);
    d = `M${{x1}},${{y1}} C${{x1 + bend}},${{y1}} ${{x2 + bend}},${{y2}} ${{x2 + 2}},${{y2}}`;
  }} else {{
    const right = r2.left > r1.left;
    x1 = (right ? r1.right : r1.left) - g.left; y1 = r1.top + r1.height / 2 - g.top;
    x2 = (right ? r2.left : r2.right) - g.left; y2 = r2.top + r2.height / 2 - g.top;
    const mid = (x1 + x2) / 2;
    d = `M${{x1}},${{y1}} C${{mid}},${{y1}} ${{mid}},${{y2}} ${{x2 + (right ? -2 : 2)}},${{y2}}`;
  }}
  const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  p.setAttribute('d', d); p.setAttribute('fill', 'none'); p.setAttribute('stroke', colour);
  p.setAttribute('stroke-width', '1.6'); p.setAttribute('marker-end', 'url(#arrow)'); p.setAttribute('opacity', '.55');
  svg.appendChild(p);
}}
</script></body></html>"""


# ---------------------------------------------------------------- flow

def flow_html() -> str:
    def card(title: str, lines: list[str], colour: str, icon: str = '') -> str:
        items = ''.join(f'<li>{line}</li>' for line in lines)
        return (f'<div class="card" style="--c:{colour}"><div class="ct">{icon} {title}</div>'
                f'<ul>{items}</ul></div>')

    sources = [
        card('Office staff, in the screens', ['Complaints (name + mobile)', 'Work done and scheme work',
                                              'Events and invitations', 'Expenses'], '#b45309', '🧑‍💼'),
        card('Old complaint files', ['Excel / CSV upload, cleaned line by line'], '#b45309', '📄'),
        card('Document reader (PDF)', ['ECI voter roll parts', 'Form 20 booth results'], '#1d4ed8', '🔍'),
        card('Data pack (CSV)', ['Villages, circles, parts', 'Past election results', 'ZP gat / PS gan list'],
             '#0f766e', '📦'),
        card('Every hour', ['Alert rules check complaints', 'Event reminders'], '#4338ca', '⏱️'),
    ]
    stores = f"""
<div class="side case"><div class="sidet">Casework side <span>(schema dbo, user politex_casework)</span></div>
 {card('Complaints', ['<code>complaint</code> + <code>complaint_event</code> (timeline)',
                      '<code>complaint_attachment</code>, <code>alert</code>', 'lists: category, status, priority'],
       '#b45309')}
 {card('Help given', ['<code>work_record</code>: one row per person',
                      '<code>scheme_work</code>: one work, many people', '<code>event</code>, <code>expense</code>'],
       '#be185d')}
 {card('AI', ['<code>ai_suggestion</code>: every AI answer and what staff did with it'], '#be185d')}
</div>
<div class="wall"><span>PURPOSE WALL · never joined</span></div>
<div class="side camp"><div class="sidet">Campaign side <span>(schema campaign + election tables, user politex_campaign)</span></div>
 {card('Voters', ['<code>elector</code>: the electoral roll', '<code>family</code>: families and heads'], '#7c2d12')}
 {card('Local bodies', ['<code>village_gan</code>, <code>part_prabhag</code>, <code>part_village</code>'],
       '#7c2d12')}
 {card('Elections and PDFs', ['<code>election</code>, <code>booth_result</code>', '<code>doc_batch</code> → '
                              '<code>doc_record</code> (checked before saving)'], '#1d4ed8')}
</div>
<div class="shared">{card('Shared by both sides', ['<code>geo_node</code>: every place as a tree (constituency → '
                                                   'tehsil → ZP gat → PS gan → village / ward → booth)',
                                                   '<code>app_user</code>, roles and permissions',
                                                   '<code>audit_log</code>: who saw or changed what'],
                                     '#0f766e', '🔗')}</div>"""
    uses = [
        card('Screens', ['Dashboard and ward map', 'Grievances, Work done, Events', 'Voter roll, map, families'],
             '#334155', '🖥️'),
        card('Super Data', ['<code>vw_super_data</code>: everyone helped, with name + mobile, for calls'],
             '#be185d', '📞'),
        card('AI assistant', ['Gets <b>counts only</b> (no names)', 'Report export adds names + mobiles straight '
                              'from the database'], '#7c3aed', '✨'),
        card('Exports', ['PDF / Excel / CSV', 'every full-number export is in <code>audit_log</code>'], '#334155', '⬇️'),
    ]
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{STYLE}
body {{ width: 2200px; padding: 40px 44px; }}
.cols {{ display: grid; grid-template-columns: 420px 1fr 420px; gap: 70px; margin-top: 30px; align-items: start; }}
.col h2 {{ font-size: 19px; margin-bottom: 14px; color: #334155; text-transform: uppercase; letter-spacing: .06em; }}
.stack {{ display: flex; flex-direction: column; gap: 16px; }}
.card {{ background: #fff; border: 1.5px solid color-mix(in srgb, var(--c) 40%, white);
         border-left: 6px solid var(--c); border-radius: 12px; padding: 12px 16px;
         box-shadow: 0 1px 3px rgba(15,23,42,.07); }}
.ct {{ font-weight: 700; font-size: 17px; color: var(--c); }}
ul {{ margin: 6px 0 0 18px; padding: 0; font-size: 15px; line-height: 1.55; color: #334155; }}
code {{ font-family: ui-monospace, Consolas, monospace; font-size: 13.5px; background: #f1f5f9; padding: 0 4px;
        border-radius: 4px; color: #0f172a; }}
.db {{ border: 3px solid #0f172a; border-radius: 20px; padding: 20px; background: #fff; position: relative; }}
.dbt {{ font-size: 20px; font-weight: 700; margin-bottom: 14px; }} .dbt span {{ font-weight: 400; color: #64748b;
        font-size: 15px; }}
.split {{ display: grid; grid-template-columns: 1fr 56px 1fr; gap: 0; }}
.side {{ display: flex; flex-direction: column; gap: 12px; padding: 12px; border-radius: 14px; }}
.side.case {{ background: #fffbeb; }} .side.camp {{ background: #fef2f2; }}
.sidet {{ font-weight: 700; font-size: 16px; }} .sidet span {{ font-weight: 400; color: #64748b; font-size: 13px; }}
.wall {{ position: relative; display: flex; align-items: center; justify-content: center; }}
.wall::before {{ content: ''; position: absolute; top: 0; bottom: 0; left: 50%; border-left: 5px dashed #dc2626; }}
.wall span {{ writing-mode: vertical-rl; transform: rotate(180deg); background: #fff; color: #dc2626;
              font-weight: 800; font-size: 14px; letter-spacing: .12em; padding: 10px 2px; position: relative; }}
.shared {{ margin-top: 16px; }}
.note {{ margin-top: 14px; font-size: 14px; color: #475569; display: flex; gap: 22px; flex-wrap: wrap; }}
.arrow {{ position: absolute; top: 50%; font-size: 56px; color: #94a3b8; transform: translateY(-50%); }}
.arrow.l {{ left: -64px; }} .arrow.r {{ right: -64px; }}
</style></head><body>
<h1>How data flows through the Politex database</h1>
<div class="sub">One database per office (politician). Left: where data comes from · middle: where it is kept ·
 right: who uses it.</div>
<div class="cols">
 <div class="col"><h2>Comes in from</h2><div class="stack">{''.join(sources)}</div></div>
 <div class="col"><h2>Kept in the office's database</h2>
  <div class="db"><span class="arrow l">➜</span><span class="arrow r">➜</span>
   <div class="dbt">SQL Server <span>· changes only through numbered scripts in db/migrations</span></div>
   <div class="split">{stores}</div>
   <div class="note"><span>🔒 Mobiles and addresses are encrypted; most roles see ******1234</span>
   <span>🧾 Every change and every full-number view is written to <code>audit_log</code></span></div>
  </div></div>
 <div class="col"><h2>Used by</h2><div class="stack">{''.join(uses)}</div></div>
</div></body></html>"""


def render(html_text: str, out: Path, width: int, height: int) -> None:
    browser = next((b for b in BROWSERS if Path(b).exists() or shutil.which(b)), None)
    if browser is None:
        sys.exit('Chrome or Edge is needed to draw the PNG files.')
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / 'page.html'
        page.write_text(html_text, encoding='utf-8')
        subprocess.run([browser, '--headless=new', '--disable-gpu', '--hide-scrollbars',
                        f'--user-data-dir={Path(tmp) / "profile"}', '--force-device-scale-factor=2',
                        f'--window-size={width},{height}', f'--screenshot={out}', '--virtual-time-budget=4000',
                        page.as_uri()], check=True, capture_output=True, timeout=120)
    print(f'Wrote {out.relative_to(ROOT)}')


if __name__ == '__main__':
    DOCS.mkdir(exist_ok=True)
    render(flow_html(), DOCS / 'database-flow.png', 2200, 1020)
    render(relations_html(), DOCS / 'database-relations.png', 2600, 1760)
