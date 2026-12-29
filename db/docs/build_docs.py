"""
Builds the database documentation from db/docs/descriptions.py and the live database:

  python db/docs/build_docs.py            writes db/migrations/033_descriptions.sql and docs/DATABASE.md, and
                                          lists tables or columns that still have no description
  python db/docs/build_docs.py --check    only lists what is missing (exit code 1 if anything is)

Run it from Politex-Backend after adding a table or column, then apply the migration
(python -m app.cli tenant migrate).
"""

import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

from descriptions import GLOSSARY, column_note, table_note  # noqa: E402

from app.core.db import query  # noqa: E402

AREAS = [
    ('Places', ['constituency', 'geo_level', 'geo_level_child', 'geo_node', 'geo_alias', 'revenue_circle',
                'ac_village', 'data_source', 'constituency_fact']),
    ('Users and access', ['app_user', 'role', 'permission', 'role_permission', 'auth_session', 'audit_log',
                          'cadre', 'cadre_designation', 'department']),
    ('Complaints (grievances)', ['complaint', 'complaint_category', 'complaint_status', 'complaint_status_transition',
                                 'complaint_event', 'complaint_attachment', 'priority', 'source_channel', 'language',
                                 'text_cleaning_rule', 'import_batch', 'import_row', 'alert', 'alert_rule']),
    ('Work done, events and expenses', ['work_type', 'work_record', 'scheme_work', 'event', 'event_type',
                                        'notification', 'notification_read', 'expense']),
    ('AI and settings', ['ai_suggestion', 'app_setting', 'schema_migration']),
    ('Election history', ['election', 'election_candidate', 'party', 'representative', 'pc_segment',
                          'booth_result', 'booth_candidate_votes']),
    ('Document reader', ['doc_batch', 'doc_page', 'doc_record']),
    ('Campaign data (kept apart from complaints)', ['elector', 'family', 'family_first_load_backup',
                                                    'part_village', 'village_gan', 'part_prabhag']),
]

MIGRATION = ROOT / 'db' / 'migrations' / '033_descriptions.sql'
DOC = ROOT / 'docs' / 'DATABASE.md'


def sql_text(text: str) -> str:
    return "N'" + text.replace("'", "''") + "'"


def load():
    objects = query("""SELECT TABLE_SCHEMA AS s, TABLE_NAME AS t, TABLE_TYPE AS kind FROM INFORMATION_SCHEMA.TABLES
                       ORDER BY TABLE_SCHEMA, TABLE_NAME""")
    columns = defaultdict(list)
    for c in query("""SELECT TABLE_SCHEMA AS s, TABLE_NAME AS t, COLUMN_NAME AS c, DATA_TYPE AS type,
                             CHARACTER_MAXIMUM_LENGTH AS len, IS_NULLABLE AS nullable
                      FROM INFORMATION_SCHEMA.COLUMNS ORDER BY TABLE_SCHEMA, TABLE_NAME, ORDINAL_POSITION"""):
        columns[f"{c['s']}.{c['t']}"].append(c)
    links = defaultdict(dict)
    for f in query("""SELECT OBJECT_SCHEMA_NAME(fk.parent_object_id) + '.' + OBJECT_NAME(fk.parent_object_id) AS t,
                             COL_NAME(k.parent_object_id, k.parent_column_id) AS c,
                             OBJECT_SCHEMA_NAME(fk.referenced_object_id) + '.' + OBJECT_NAME(fk.referenced_object_id)
                               + '.' + COL_NAME(k.referenced_object_id, k.referenced_column_id) AS ref
                      FROM sys.foreign_keys fk JOIN sys.foreign_key_columns k ON k.constraint_object_id = fk.object_id"""):
        links[f['t']].setdefault(f['c'], f['ref'])
    keys = defaultdict(set)
    for k in query("""SELECT OBJECT_SCHEMA_NAME(i.object_id) + '.' + OBJECT_NAME(i.object_id) AS t,
                             COL_NAME(ic.object_id, ic.column_id) AS c
                      FROM sys.indexes i JOIN sys.index_columns ic ON ic.object_id = i.object_id
                       AND ic.index_id = i.index_id WHERE i.is_primary_key = 1"""):
        keys[k['t']].add(k['c'])
    return objects, columns, links, keys


def type_of(c: dict) -> str:
    if c['len'] is None:
        return c['type']
    return f"{c['type']}({'max' if c['len'] == -1 else c['len']})"


def main() -> None:
    check_only = '--check' in sys.argv
    objects, columns, links, keys = load()
    missing = []
    statements = []
    for o in objects:
        name = f"{o['s']}.{o['t']}"
        kind = 'VIEW' if o['kind'] == 'VIEW' else 'TABLE'
        note = table_note(name)
        if note:
            statements.append(f"EXEC dbo.usp_describe '{o['s']}', '{o['t']}', NULL, {sql_text(note)}, '{kind}';")
        else:
            missing.append(name)
        if kind == 'VIEW':
            continue
        for c in columns[name]:
            text = column_note(name, c['c'])
            if text:
                statements.append(f"EXEC dbo.usp_describe '{o['s']}', '{o['t']}', '{c['c']}', {sql_text(text)}, "
                                  f"'{kind}';")
            else:
                missing.append(f"{name}.{c['c']}")

    if missing:
        print(f'{len(missing)} without a description (add them to db/docs/descriptions.py):')
        for m in missing:
            print('  ' + m)
    else:
        print('Every table, view and table column is described.')
    if check_only:
        sys.exit(1 if missing else 0)

    MIGRATION.write_text(f"""/* =====================================================================
   033 – Plain-English descriptions of every table and column
   Stored as MS_Description, which SSMS and Azure Data Studio show when you
   hover a table or column. Generated by db/docs/build_docs.py from
   db/docs/descriptions.py: edit that file and run the script again rather
   than editing this one. Also written to docs/DATABASE.md.
   Run 032 first. Safe to run twice.
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

-- Adds or replaces the description of a table, view or column
CREATE OR ALTER PROCEDURE dbo.usp_describe
  @schema SYSNAME, @object SYSNAME, @column SYSNAME, @text NVARCHAR(3750), @kind VARCHAR(10) = 'TABLE'
AS
BEGIN
  SET NOCOUNT ON;
  IF OBJECT_ID(QUOTENAME(@schema) + '.' + QUOTENAME(@object)) IS NULL RETURN;
  DECLARE @level2 VARCHAR(10) = CASE WHEN @column IS NULL THEN NULL ELSE 'COLUMN' END;
  IF EXISTS (SELECT 1 FROM sys.extended_properties
             WHERE major_id = OBJECT_ID(QUOTENAME(@schema) + '.' + QUOTENAME(@object)) AND name = 'MS_Description'
               AND minor_id = COALESCE(COLUMNPROPERTY(OBJECT_ID(QUOTENAME(@schema) + '.' + QUOTENAME(@object)),
                                                      @column, 'ColumnId'), 0))
    EXEC sys.sp_updateextendedproperty 'MS_Description', @text, 'SCHEMA', @schema, @kind, @object,
                                       @level2, @column;
  ELSE
    EXEC sys.sp_addextendedproperty 'MS_Description', @text, 'SCHEMA', @schema, @kind, @object,
                                    @level2, @column;
END;
GO

{chr(10).join(statements)}
GO
""", encoding='utf-8')

    lines = ['# Politex database', '',
             'Written for someone new to the project. Generated by `python db/docs/build_docs.py` from '
             '`db/docs/descriptions.py` and the live database: edit those, not this file. The same descriptions '
             'are stored in the database itself (hover a table or column in SSMS or Azure Data Studio).', '',
             'Diagrams: [how data flows](database-flow.png) · [how the tables relate](database-relations.png)', '',
             '## How it is organised', '',
             '- **One database per office (politician).** A small catalog database lists the offices; '
             'see `docs/ONBOARDING.md`.',
             '- **Two schemas.** `dbo` holds the office\'s work (complaints, work done, events, users, places, '
             'elections); `campaign` holds voter and family data. The two are kept apart by the purpose wall: '
             'complaint screens cannot read campaign tables and the other way round.',
             '- **Places are one tree.** Every place (constituency, tehsil, ZP gat, PS gan, village, ward, booth) '
             'is a row of `geo_node`; tables point to a place with a `geo_code`.',
             '- **Lists are tables.** Statuses, categories, priorities, kinds of help… are small tables with a '
             '`code`; other tables store that code.',
             '- **Contact details are protected.** Mobiles and addresses are stored encrypted; `…_hash` finds the '
             'same number again and `…_last4` is what most roles see. Every view of a full number is in '
             '`audit_log`.',
             '- **Changes are scripts.** Each change to the structure is a numbered file in `db/migrations`, '
             'recorded in `schema_migration` when applied.', '',
             '## Words used in names', '', '| Term | Meaning |', '|---|---|']
    lines += [f'| {k} | {v} |' for k, v in GLOSSARY.items()]
    by_name = {o['t']: o for o in objects if o['kind'] == 'BASE TABLE'}
    listed = set()
    for area, tables in AREAS:
        lines += ['', f'## {area}', '']
        for t in tables:
            o = by_name.get(t)
            if not o:
                continue
            listed.add(t)
            name = f"{o['s']}.{t}"
            lines += [f'### `{name}`', '', table_note(name) or '', '', '| Column | Type | Meaning | Links to |',
                      '|---|---|---|---|']
            for c in columns[name]:
                mark = ' 🔑' if c['c'] in keys[name] else ''
                req = '' if c['nullable'] == 'YES' else ' (required)'
                lines.append(f"| `{c['c']}`{mark} | {type_of(c)}{req} | {column_note(name, c['c']) or ''} | "
                             f"{('`' + links[name][c['c']] + '`') if c['c'] in links[name] else ''} |")
            lines.append('')
    rest = [o for o in objects if o['kind'] == 'BASE TABLE' and o['t'] not in listed]
    if rest:
        lines += ['## Other tables', ''] + [f"- `{o['s']}.{o['t']}`: {table_note(o['s'] + '.' + o['t']) or ''}"
                                             for o in rest]
    lines += ['', '## Views (ready-made queries)', '', '| View | What it gives |', '|---|---|']
    lines += [f"| `{o['s']}.{o['t']}` | {table_note(o['s'] + '.' + o['t']) or ''} |"
              for o in objects if o['kind'] == 'VIEW']
    lines += ['', '🔑 = part of the table\'s key (unique for each row).', '']
    DOC.parent.mkdir(exist_ok=True)
    DOC.write_text('\n'.join(lines), encoding='utf-8')
    print(f'Wrote {MIGRATION.relative_to(ROOT)} ({len(statements)} descriptions) and {DOC.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
