/* =====================================================================
   011 – Contact answer recorded on the call, not on the Work done form
   - work_record.contact_consent becomes NULL-able like complaint's:
     NULL = not asked yet, 1 = agreed, 0 = said no. The Work done form no
     longer asks; the team records the answer in Super Data when they call.
     Existing 0s only meant "box not ticked", so they become NULL.
   - Super Data shows the full number unless the person said no.
   Run 009 and 010 first. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 011_contact_not_asked.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

DECLARE @df SYSNAME = (SELECT d.name FROM sys.default_constraints d
                       JOIN sys.columns c ON c.object_id = d.parent_object_id AND c.column_id = d.parent_column_id
                       WHERE d.parent_object_id = OBJECT_ID('dbo.work_record') AND c.name = 'contact_consent');
IF @df IS NOT NULL
BEGIN
  EXEC ('ALTER TABLE dbo.work_record DROP CONSTRAINT ' + @df);
  ALTER TABLE dbo.work_record ALTER COLUMN contact_consent BIT NULL;
  UPDATE dbo.work_record SET contact_consent = NULL WHERE contact_consent = 0;
END;
GO

IF COL_LENGTH('dbo.work_record', 'contact_consent_at') IS NULL
  ALTER TABLE dbo.work_record ADD contact_consent_at DATETIME2(0) NULL;
GO

-- contact_consent: NULL not asked, 1 agreed, 0 said no (both sources)
CREATE OR ALTER VIEW dbo.vw_super_data
AS
SELECT 'COMPLAINT' AS source, v.ticket_no AS source_ref, v.citizen_name AS person_name,
       c.citizen_mobile AS person_mobile, v.citizen_mobile_last4 AS mobile_last4, v.citizen_mobile_hash AS mobile_hash,
       v.geo_code, v.place_name, v.place_name_mr, v.ward_name,
       v.category_name AS what_en, v.category_name_mr AS what_mr, v.description AS details,
       CAST(DATEADD(MINUTE, 330, COALESCE(v.resolved_at, v.closed_at)) AS DATE) AS done_on,
       c.contact_consent
FROM dbo.vw_complaint_list v
JOIN dbo.complaint c ON c.complaint_id = v.complaint_id
WHERE v.status_code IN ('RESOLVED', 'CLOSED') AND v.anonymised_at IS NULL AND v.citizen_name IS NOT NULL
UNION ALL
SELECT 'WORK', CAST(w.work_id AS VARCHAR(30)), w.person_name,
       w.person_mobile, w.mobile_last4, w.mobile_hash,
       w.geo_code, g.name_en, g.name_mr, wg.name_en,
       t.name_en, t.name_mr, w.description,
       w.work_date,
       w.contact_consent
FROM dbo.work_record w
JOIN dbo.work_type t ON t.code = w.work_type
JOIN dbo.geo_node g  ON g.code = w.geo_code
OUTER APPLY dbo.fn_geo_ward(w.geo_code) wd
LEFT JOIN dbo.geo_node wg ON wg.code = wd.ward_code;
GO

UPDATE dbo.app_setting SET setting_value = '2.10.0' WHERE setting_key = 'schema_version';
GO
