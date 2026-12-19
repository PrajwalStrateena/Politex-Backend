/* =====================================================================
   005 – Alert rules editable under Masters
   The office tunes the thresholds itself (% rise, minimum count, days):
   alert_rule gets updated_at like the other masters, and checks that
   keep each number sensible. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 005_alert_rule_settings.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF COL_LENGTH('dbo.alert_rule', 'updated_at') IS NULL
  ALTER TABLE dbo.alert_rule ADD updated_at DATETIME2(0) NOT NULL
    CONSTRAINT df_alert_rule_updated DEFAULT SYSUTCDATETIME();
GO

IF OBJECT_ID('dbo.ck_alert_rule_numbers') IS NULL
  ALTER TABLE dbo.alert_rule ADD CONSTRAINT ck_alert_rule_numbers CHECK (
        (window_days   IS NULL OR window_days   BETWEEN 1 AND 90)
    AND (threshold_pct IS NULL OR threshold_pct BETWEEN 1 AND 1000)
    AND (min_count     IS NULL OR min_count     BETWEEN 1 AND 1000)
    AND (stale_days    IS NULL OR stale_days    BETWEEN 1 AND 90));
GO

UPDATE dbo.app_setting SET setting_value = '2.4.0' WHERE setting_key = 'schema_version';
GO
