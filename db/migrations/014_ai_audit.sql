/* =====================================================================
   014 – AI use in the audit log
   Each time complaint text or an office summary is sent to a language
   model (suggest a category, draft a reply, a briefing, event wishes), a
   row with action AI records who, which record, which model and whether
   it ran on this machine or in the cloud. Never the text itself.
   Run 006 first. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 014_ai_audit.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('dbo.ck_audit_log_action') IS NOT NULL
  ALTER TABLE dbo.audit_log DROP CONSTRAINT ck_audit_log_action;
ALTER TABLE dbo.audit_log ADD CONSTRAINT ck_audit_log_action CHECK (action IN
  ('INSERT', 'UPDATE', 'DELETE', 'IMPORT', 'LOGIN', 'LOGIN_FAILED', 'LOGOUT', 'REVEAL',
   'PASSWORD_CHANGE', 'PASSWORD_RESET', 'DENIED', 'EXPORT', 'ERASE', 'ANONYMISE', 'AI'));
GO

UPDATE dbo.app_setting SET setting_value = '2.13.0' WHERE setting_key = 'schema_version';
GO
