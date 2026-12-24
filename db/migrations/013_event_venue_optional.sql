/* =====================================================================
   013 – Event venue optional
   The Add event form now asks only for the event, its date and time, and
   who invited (name, mobile, village), so dbo.event.venue may be empty.
   The title is filled in by the API from the type and the inviter's name.
   Run 012 first. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 013_event_venue_optional.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID('dbo.event') AND name = 'venue' AND is_nullable = 0)
  ALTER TABLE dbo.event ALTER COLUMN venue NVARCHAR(300) NULL;
GO

UPDATE dbo.app_setting SET setting_value = '2.12.0' WHERE setting_key = 'schema_version';
GO
