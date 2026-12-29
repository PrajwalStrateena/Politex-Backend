# Politex database (SQL Server)

| File | Use |
| --- | --- |
| `Politex.bak` | Ready-to-restore backup. Made on SQL Server 2025, so it restores on **SQL Server 2025 or later** only. |
| `politex_schema_and_seed.sql` | The same database as a script, migrations included. Runs on **SQL Server 2019 or later**, including Azure SQL. |
| `migrations/` | Changes to apply to an existing database, in order. `002_grievance_tracking.sql`: consent on complaints, department on users, timeline event types, the privacy notice, the council as a ward. `003_auth.sql`: sign-in (lockout, sessions, area limit for field staff), the System administrator role and `users.manage` permission, wider audit log. `004_alerts_and_language.sql`: alert rules close their own alerts when the reason is gone (no longer rising, due date moved, followed up), and category keywords in English letters (pani, rasta, vij …). `005_alert_rule_settings.sql`: alert thresholds editable under Masters → Alert rules (with limits). All are safe to run twice. `006_privacy.sql`: encrypted citizen contact columns, retention and audit actions (then run `python -m app.cli encrypt-pii`). `007_village_coordinates.sql`: map points for 16 villages from OpenStreetMap / Wikidata. `008_cadre_designations.sql`: karyakarta roles as a table (no longer in the app's code). `015_document_reader.sql`: the Document reader (PDFs read into checked data), Form 20 booth results, and the voter roll in its own `campaign` schema with the `documents.read` / `campaign.view` permissions. `016_voter_map.sql`: which village each voter roll part belongs to (`campaign.part_village`), for the Voter map. `018_village_boundaries.sql` (generated): Census 2011 village outlines for Sangamner, the villages of AC 217 with their revenue circle and polling station numbers from the Collector's AC 217 map (`dbo.ac_village`, `dbo.revenue_circle`), and the AC 217 outline rebuilt from its villages. `017_constituency_boundary.sql`: the AC 217 outline (DataMeet, from ECI's polling station site) for the Voter map. `Politex.bak` predates 004: run 004 to 008 after restoring. |

**Several offices** (`docs/ONBOARDING.md`): `catalog/` makes the catalog database that lists the offices;
`tenant/blank_constituency.sql` empties a freshly built database of Sangamner's data for a new office, whose own
data then comes from a data pack (`tenant/data-pack-template/`). `python -m app.cli tenant create` and
`tenant migrate --all` run these scripts and `migrations/` for you (no sqlcmd needed); `023_tenancy.sql` adds
`dbo.schema_migration`, which records the migrations each database has had. **A migration changes the schema or
the shared lists only; one office's places or results go in its data pack, never in a migration.**

The database holds **no sample or made-up records**. Every data row comes from a public source listed in `dbo.data_source` (Election Commission of India results, Wikipedia pages citing ECI and Census 2011). Complaints, users, cadre and alerts are empty until the office starts using the app.

## What's loaded for 217 – Sangamner

| Data | Rows | Notes |
| --- | --- | --- |
| Constituency profile | 1 | AC 217, Ahilyanagar district, Shirdi (SC) Lok Sabha, General seat, MLA Amol Khatal-Patil (Shiv Sena, 2024) |
| Assembly elections | 15 (1957–2024) | Electors, turnout, valid votes, margin and candidates' votes. 2024 lists the top three and NOTA; 1,360 votes for other candidates are not itemised in the source. |
| Lok Sabha elections (Shirdi) | 2 (2019, 2024) | Vote shares as published |
| MLAs and MPs | 16 + 4 | By election year |
| Shirdi Lok Sabha segments | 6 | AC 216–221 with current MLAs |
| Geography | 153 nodes | Constituency, Sangamner tehsil with **149 villages**, Rahata tehsil (part), Sangamner Municipal Council |
| Census 2011 figures | 13 | Taluka population, area, SC/ST share, sex ratio, city population |
| Government offices | 12 | Office names and head designations only, no contacts |
| Workflow settings | — | Priorities with SLA hours, complaint categories and statuses, roles and permissions, alert rules, text-cleaning rules |

**Not loaded, because no verified source was found:** polling booths and voters per booth, Gram Panchayat / ZP gat / PS gan grouping, Municipal Council prabhags, LGD and census codes, which Rahata villages fall in the constituency, Marathi names for 119 villages, map boundaries and office phone numbers. Load these from the CEO Maharashtra part list, the LGD directory and the Municipal Council.

Village names are spelled as the source publishes them (e.g. "Ghargon", "Jorvee"). Common spellings are added as aliases in `dbo.geo_alias` so imports still match.

## First sign-in

The backup and the script contain **no user accounts**. After restoring, create the first administrator from `Politex-Backend` (it prints a one-time password):

```bash
.venv\Scripts\python -m app.cli create-user --code ADMIN --name "System administrator" --email admin@office.in --role ADMIN
```

## Restore the backup

SSMS: right-click **Databases → Restore Database… → Device → Politex.bak**.

Or from a terminal (change the folder to your instance's DATA folder):

```sql
RESTORE DATABASE Politex FROM DISK = N'C:\path\to\Politex.bak'
WITH MOVE 'Politex'     TO N'C:\Program Files\Microsoft SQL Server\MSSQL17.MSSQLSERVER\MSSQL\DATA\Politex.mdf',
     MOVE 'Politex_log' TO N'C:\Program Files\Microsoft SQL Server\MSSQL17.MSSQLSERVER\MSSQL\DATA\Politex_log.ldf',
     RECOVERY;
```

## Or build it from the script

```bash
sqlcmd -S localhost -E -C -Q "CREATE DATABASE Politex COLLATE Latin1_General_100_CI_AS_SC_UTF8"
sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i politex_schema_and_seed.sql
```

Keep `-I` (QUOTED_IDENTIFIER on) and `-f 65001` (UTF-8), or the Marathi and Hindi text breaks.

## What's inside

| Area | Objects |
| --- | --- |
| Political data | `party`, `election`, `election_candidate`, `representative`, `pc_segment`, `constituency_fact`, `data_source`, view `vw_election_result` |
| Masters | `constituency`, `geo_level`, `geo_node`, `geo_alias`, `department`, `priority`, `complaint_category`, `complaint_status` and `complaint_status_transition`, `source_channel`, `language`, `role`, `permission`, `app_user`, `cadre` |
| Grievance tracking | `complaint` (ward/place, status, citizen, SLA due date, assignment, resolution), `complaint_event` (timeline), `complaint_attachment`, `usp_complaint_change_status` |
| Import and cleaning | `import_batch`, `import_row`, `text_cleaning_rule`, `fn_clean_indic_text`, `fn_clean_mobile`, `fn_match_geo` |
| Alerts | `alert_rule`, `alert`, `usp_run_alert_rules` |
| Dashboard and map | `vw_dashboard_summary`, `vw_ward_stats`, `vw_category_stats`, `vw_department_stats`, `vw_complaint_daily`, `vw_complaint_list` |

**Wards**: until prabhag and Gram Panchayat lists are loaded, each village counts as its own ward and Sangamner Municipal Council counts as one ward (`geo_level.is_ward`).

**Privacy notice**: the Marathi and English notice read to citizens at intake is in `app_setting` (`privacy_notice_mr`, `privacy_notice_en`, `privacy_notice_version`). It is a **draft** until the legal review; each complaint stores the notice version it was taken under.

**Attachments** are files on disk under `Politex-Backend/storage/attachments`, not in the database. Back that folder up together with the database.

The backend connects with Windows login to `localhost/Politex` by default; see `DB_*` in `.env.example`.
