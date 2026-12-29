/* =====================================================================
   026 – Purpose wall (P02): complaint records and election / campaign
         data can never be read in the same database session
   - Two database users without a login: politex_casework and
     politex_campaign. The API switches to one of them on every connection
     made for a request (EXECUTE AS USER, app/core/purpose.py):
       casework  complaints, dashboard, alerts, Work done, Super Data,
                 events, notifications, imports, privacy, AI help
       campaign  voter roll, families, voter map, document reader,
                 election history
     Sign-in, masters, settings and the audit log are shared reference
     data, readable by both.
   - casework is DENIED the campaign schema (voter roll, families, part
     villages), election results, booth results and the document reader's
     tables. campaign is DENIED complaints and their timeline, attachments,
     alerts, Work done, events and every complaint view and Super Data.
     A query that joins the two fails in SQL Server itself, whatever the
     code says. A DENY wins over the db_datareader / db_datawriter roles.
   - Checked by: python -m app.cli check-purpose-wall (tries the forbidden
     reads under each user and looks for views or procedures that read
     both sides, which ownership chaining would let through).
   Run 025 first. Safe to run twice; objects added later are denied by
   running this again (tenant migrate runs it only once: add new tables
   to the lists below in a new migration).
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF DATABASE_PRINCIPAL_ID('politex_casework') IS NULL CREATE USER politex_casework WITHOUT LOGIN;
IF DATABASE_PRINCIPAL_ID('politex_campaign') IS NULL CREATE USER politex_campaign WITHOUT LOGIN;
GO
ALTER ROLE db_datareader ADD MEMBER politex_casework;
ALTER ROLE db_datawriter ADD MEMBER politex_casework;
ALTER ROLE db_datareader ADD MEMBER politex_campaign;
ALTER ROLE db_datawriter ADD MEMBER politex_campaign;
GRANT EXECUTE TO politex_casework;
GRANT EXECUTE TO politex_campaign;
GO

IF SCHEMA_ID('campaign') IS NOT NULL
  DENY SELECT, INSERT, UPDATE, DELETE ON SCHEMA::campaign TO politex_casework;
GO

DECLARE @deny TABLE (obj SYSNAME, who SYSNAME);
INSERT INTO @deny (obj, who) VALUES
  -- election and campaign data, kept from casework
  ('dbo.election', 'politex_casework'), ('dbo.election_candidate', 'politex_casework'),
  ('dbo.representative', 'politex_casework'), ('dbo.pc_segment', 'politex_casework'),
  ('dbo.booth_result', 'politex_casework'), ('dbo.booth_candidate_votes', 'politex_casework'),
  ('dbo.vw_election_result', 'politex_casework'), ('dbo.doc_batch', 'politex_casework'),
  ('dbo.doc_page', 'politex_casework'), ('dbo.doc_record', 'politex_casework'),
  -- complaint records and the people the office helped, kept from campaign
  ('dbo.complaint', 'politex_campaign'), ('dbo.complaint_event', 'politex_campaign'),
  ('dbo.complaint_attachment', 'politex_campaign'), ('dbo.alert', 'politex_campaign'),
  ('dbo.work_record', 'politex_campaign'), ('dbo.event', 'politex_campaign'),
  ('dbo.import_batch', 'politex_campaign'), ('dbo.import_row', 'politex_campaign'),
  ('dbo.notification', 'politex_campaign'), ('dbo.expense', 'politex_campaign'),
  ('dbo.vw_complaint_list', 'politex_campaign'), ('dbo.vw_dashboard_summary', 'politex_campaign'),
  ('dbo.vw_ward_stats', 'politex_campaign'), ('dbo.vw_category_stats', 'politex_campaign'),
  ('dbo.vw_department_stats', 'politex_campaign'), ('dbo.vw_complaint_daily', 'politex_campaign'),
  ('dbo.vw_super_data', 'politex_campaign');

DECLARE @sql NVARCHAR(MAX) = N'';
SELECT @sql += N'DENY SELECT, INSERT, UPDATE, DELETE ON OBJECT::' + d.obj + N' TO ' + QUOTENAME(d.who) + N';' + CHAR(10)
FROM @deny d WHERE OBJECT_ID(d.obj) IS NOT NULL;
EXEC (@sql);
GO

UPDATE dbo.app_setting SET setting_value = '2.26.0' WHERE setting_key = 'schema_version';
GO
