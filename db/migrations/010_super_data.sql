/* =====================================================================
   010 – Super Data
   One ready-made contact list of everyone the MLA office has helped:
   citizens whose complaints were resolved (Resolved or Closed, details not
   removed) and people in the Work done register (009).
   - complaint.contact_consent: whether the citizen agreed that the MLA's
     team may contact them later (asked e.g. on the call confirming the
     resolution). NULL = not asked. Complainants were told their details are
     used only for their complaint, so the full number is shown in Super Data
     only when this is 1.
   - dbo.vw_super_data: both sources in the same columns.
   Run 009_work_done.sql first. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 010_super_data.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF COL_LENGTH('dbo.complaint', 'contact_consent') IS NULL
  ALTER TABLE dbo.complaint ADD contact_consent BIT NULL, contact_consent_at DATETIME2(0) NULL;
GO

CREATE OR ALTER VIEW dbo.vw_super_data
AS
SELECT 'COMPLAINT' AS source, v.ticket_no AS source_ref, v.citizen_name AS person_name,
       c.citizen_mobile AS person_mobile, v.citizen_mobile_last4 AS mobile_last4, v.citizen_mobile_hash AS mobile_hash,
       v.geo_code, v.place_name, v.place_name_mr, v.ward_name,
       v.category_name AS what_en, v.category_name_mr AS what_mr, v.description AS details,
       CAST(DATEADD(MINUTE, 330, COALESCE(v.resolved_at, v.closed_at)) AS DATE) AS done_on,
       CAST(COALESCE(c.contact_consent, 0) AS BIT) AS contact_consent,
       CAST(CASE WHEN c.contact_consent IS NULL THEN 0 ELSE 1 END AS BIT) AS consent_asked
FROM dbo.vw_complaint_list v
JOIN dbo.complaint c ON c.complaint_id = v.complaint_id
WHERE v.status_code IN ('RESOLVED', 'CLOSED') AND v.anonymised_at IS NULL AND v.citizen_name IS NOT NULL
UNION ALL
SELECT 'WORK', CAST(w.work_id AS VARCHAR(30)), w.person_name,
       w.person_mobile, w.mobile_last4, w.mobile_hash,
       w.geo_code, g.name_en, g.name_mr, wg.name_en,
       t.name_en, t.name_mr, w.description,
       w.work_date,
       w.contact_consent,
       CAST(1 AS BIT)
FROM dbo.work_record w
JOIN dbo.work_type t ON t.code = w.work_type
JOIN dbo.geo_node g  ON g.code = w.geo_code
OUTER APPLY dbo.fn_geo_ward(w.geo_code) wd
LEFT JOIN dbo.geo_node wg ON wg.code = wd.ward_code;
GO

UPDATE dbo.app_setting SET setting_value = '2.9.0' WHERE setting_key = 'schema_version';
GO
