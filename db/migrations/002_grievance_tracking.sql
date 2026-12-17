/* =====================================================================
   002 – Grievance tracking
   Consent on each complaint, department on users, more timeline event
   types, and the privacy notice shown at intake. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 002_grievance_tracking.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

-- Consent / lawful basis recorded at intake (DPDP Act)
IF COL_LENGTH('dbo.complaint', 'consent_basis') IS NULL
  ALTER TABLE dbo.complaint ADD
    consent_basis  VARCHAR(20)  NULL CONSTRAINT ck_complaint_consent
                   CHECK (consent_basis IN ('CONSENT', 'VERBAL_CONSENT', 'NO_PERSONAL_DATA')),
    consent_at     DATETIME2(0) NULL,
    notice_version VARCHAR(20)  NULL;
GO

-- Users can belong to a government office (department users)
IF COL_LENGTH('dbo.app_user', 'department_code') IS NULL
  ALTER TABLE dbo.app_user ADD department_code VARCHAR(32) NULL
    CONSTRAINT fk_app_user_department REFERENCES dbo.department(code);
GO

-- Timeline: details edited and files attached
DECLARE @ck SYSNAME = (SELECT name FROM sys.check_constraints
                       WHERE parent_object_id = OBJECT_ID('dbo.complaint_event')
                         AND definition LIKE '%event_type%');
IF @ck IS NOT NULL AND @ck <> 'ck_complaint_event_type'
  EXEC ('ALTER TABLE dbo.complaint_event DROP CONSTRAINT ' + @ck);
IF OBJECT_ID('dbo.ck_complaint_event_type') IS NULL
  ALTER TABLE dbo.complaint_event ADD CONSTRAINT ck_complaint_event_type CHECK (event_type IN
    ('CREATED', 'STATUS_CHANGE', 'ASSIGNED', 'NOTE', 'FOLLOW_UP', 'CALL', 'IMPORTED', 'UPDATED', 'ATTACHMENT'));
GO

-- Privacy notice read out or shown at intake. DRAFT: wording to be checked in the legal review.
MERGE dbo.app_setting AS t
USING (VALUES
  ('privacy_notice_version', N'2026-12-draft', N'Version stored on each complaint with its consent'),
  ('privacy_notice_mr', N'आमदार कार्यालय आपले नाव, मोबाईल क्रमांक, पत्ता आणि तक्रार केवळ संबंधित शासकीय कार्यालयाकडे आपल्या तक्रारीचा पाठपुरावा करण्यासाठी वापरेल. ही माहिती त्या कार्यालयाव्यतिरिक्त इतर कोणालाही दिली जाणार नाही आणि इतर कोणत्याही कारणासाठी वापरली जाणार नाही. आपली माहिती काढून टाकण्यासाठी आपण कधीही आमदार कार्यालयाशी संपर्क साधू शकता.',
   N'Privacy notice, Marathi (draft)'),
  ('privacy_notice_en', N'The MLA office will use your name, mobile number, address and complaint only to follow up your complaint with the government office concerned. It will not be shared with anyone other than that office or used for any other purpose. You can ask the MLA office to remove your details at any time.',
   N'Privacy notice, English (draft)')
) AS s (setting_key, setting_value, description)
ON t.setting_key = s.setting_key
WHEN MATCHED THEN UPDATE SET setting_value = s.setting_value, description = s.description
WHEN NOT MATCHED THEN INSERT (setting_key, setting_value, description) VALUES (s.setting_key, s.setting_value, s.description);
GO

-- Complaint list view: expose consent and the fields the Grievances page filters on
CREATE OR ALTER VIEW dbo.vw_complaint_list
AS
SELECT c.complaint_id, c.ticket_no, c.received_at, c.due_at,
       c.status_code, s.name_en AS status_name, s.is_open,
       c.priority_code, p.name_en AS priority_name, p.level AS priority_level,
       c.category_code, cat.name_en AS category_name, cat.name_mr AS category_name_mr,
       c.department_code, d.name_en AS department_name,
       c.geo_code, g.name_en AS place_name, g.name_mr AS place_name_mr,
       w.ward_code, wg.name_en AS ward_name, wg.name_mr AS ward_name_mr,
       c.source_channel, c.language_code, c.citizen_name, c.citizen_mobile,
       c.description, c.description_clean,
       c.assigned_user, u.full_name AS assigned_user_name,
       c.assigned_cadre, cd.full_name AS assigned_cadre_name,
       c.resolved_at, c.closed_at, c.resolution_remarks, c.consent_basis,
       CAST(CASE WHEN s.is_open = 1 AND c.due_at < SYSUTCDATETIME() THEN 1 ELSE 0 END AS BIT) AS is_overdue,
       c.updated_at
FROM dbo.complaint c
JOIN dbo.complaint_status s     ON s.code = c.status_code
JOIN dbo.priority p             ON p.code = c.priority_code
JOIN dbo.complaint_category cat ON cat.code = c.category_code
JOIN dbo.department d           ON d.code = c.department_code
LEFT JOIN dbo.geo_node g        ON g.code = c.geo_code
OUTER APPLY dbo.fn_geo_ward(c.geo_code) w
LEFT JOIN dbo.geo_node wg       ON wg.code = w.ward_code
LEFT JOIN dbo.app_user u        ON u.code = c.assigned_user
LEFT JOIN dbo.cadre cd          ON cd.code = c.assigned_cadre;
GO

-- Until prabhags are loaded, the whole Municipal Council counts as one ward.
-- fn_geo_ward picks the nearest ward level, so prabhags take over once they exist.
UPDATE dbo.geo_level SET is_ward = 1 WHERE code = 'ulb';
GO

UPDATE dbo.app_setting SET setting_value = '2.1.0' WHERE setting_key = 'schema_version';
GO
