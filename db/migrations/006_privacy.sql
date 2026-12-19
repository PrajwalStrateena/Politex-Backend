/* =====================================================================
   006 – Privacy hardening
   - Audit log: EXPORT, ERASE and ANONYMISE actions (every create, change,
     export and number reveal is now recorded by the API).
   - Citizen mobile numbers and addresses are encrypted by the API
     (AES-256-GCM, key outside the database). The columns grow to hold the
     ciphertext; citizen_mobile_hash (keyed HMAC) finds the same number for
     duplicate checks and search; citizen_mobile_last4 keeps the masked view.
     Run `python -m app.cli encrypt-pii` once after this migration to encrypt
     rows saved before it.
   - The insert trigger no longer "cleans" citizen_mobile in SQL (the API
     cleans it before encrypting; cleaning ciphertext would corrupt it).
   - Retention: complaint.anonymised_at, ANONYMISED timeline events, and the
     settings for the retention period and the privacy contact.
   Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 006_privacy.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

-- Audit actions
IF OBJECT_ID('dbo.ck_audit_log_action') IS NOT NULL
  ALTER TABLE dbo.audit_log DROP CONSTRAINT ck_audit_log_action;
ALTER TABLE dbo.audit_log ADD CONSTRAINT ck_audit_log_action CHECK (action IN
  ('INSERT', 'UPDATE', 'DELETE', 'IMPORT', 'LOGIN', 'LOGIN_FAILED', 'LOGOUT', 'REVEAL',
   'PASSWORD_CHANGE', 'PASSWORD_RESET', 'DENIED', 'EXPORT', 'ERASE', 'ANONYMISE'));
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_audit_log_created')
  CREATE INDEX ix_audit_log_created ON dbo.audit_log(created_at DESC) INCLUDE (action, table_name, user_code);
GO

-- Encrypted citizen contact details
IF COL_LENGTH('dbo.complaint', 'citizen_mobile') < 200
  ALTER TABLE dbo.complaint ALTER COLUMN citizen_mobile VARCHAR(200) NULL;
IF COL_LENGTH('dbo.complaint', 'citizen_address') < 4000
  ALTER TABLE dbo.complaint ALTER COLUMN citizen_address NVARCHAR(2000) NULL;
IF COL_LENGTH('dbo.complaint', 'citizen_mobile_hash') IS NULL
  ALTER TABLE dbo.complaint ADD citizen_mobile_hash VARBINARY(32) NULL,
                                citizen_mobile_last4 CHAR(4) NULL;
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_complaint_mobile_hash')
  CREATE INDEX ix_complaint_mobile_hash ON dbo.complaint(citizen_mobile_hash, category_code)
    WHERE citizen_mobile_hash IS NOT NULL;
GO

-- Retention
IF COL_LENGTH('dbo.complaint', 'anonymised_at') IS NULL
  ALTER TABLE dbo.complaint ADD anonymised_at DATETIME2(0) NULL;
GO
IF OBJECT_ID('dbo.ck_complaint_event_type') IS NOT NULL
  ALTER TABLE dbo.complaint_event DROP CONSTRAINT ck_complaint_event_type;
ALTER TABLE dbo.complaint_event ADD CONSTRAINT ck_complaint_event_type CHECK (event_type IN
  ('CREATED', 'STATUS_CHANGE', 'ASSIGNED', 'NOTE', 'FOLLOW_UP', 'CALL', 'IMPORTED', 'UPDATED', 'ATTACHMENT',
   'ANONYMISED'));
GO

-- Settings: retention period (empty = off until agreed with the office) and the privacy contact
MERGE dbo.app_setting AS t
USING (VALUES
  ('retention_closed_days', N'', N'Days after closing when a complaint''s citizen details are removed. Empty = off.'),
  ('privacy_contact_name', N'', N'Person who handles privacy requests and data breaches'),
  ('privacy_contact_phone', N'', N'Their phone number'),
  ('privacy_contact_email', N'', N'Their e-mail address')
) AS s (setting_key, setting_value, description)
ON t.setting_key = s.setting_key
WHEN NOT MATCHED THEN INSERT (setting_key, setting_value, description) VALUES (s.setting_key, s.setting_value, s.description);
GO

-- The API cleans and encrypts the mobile before saving it
CREATE OR ALTER TRIGGER dbo.trg_complaint_insert ON dbo.complaint
AFTER INSERT
AS
BEGIN
  SET NOCOUNT ON;
  UPDATE c SET
    due_at            = COALESCE(c.due_at, DATEADD(HOUR, p.sla_hours, c.received_at)),
    description_clean = COALESCE(c.description_clean, dbo.fn_clean_indic_text(c.description))
  FROM dbo.complaint c
  JOIN inserted i ON i.complaint_id = c.complaint_id
  JOIN dbo.priority p ON p.code = c.priority_code;

  INSERT INTO dbo.complaint_event (complaint_id, event_type, to_status, note, created_by, created_at)
  SELECT i.complaint_id,
         CASE WHEN i.import_batch_id IS NULL THEN 'CREATED' ELSE 'IMPORTED' END,
         i.status_code, N'Complaint registered', i.created_by, i.received_at
  FROM inserted i
  WHERE NOT EXISTS (SELECT 1 FROM dbo.complaint_event e WHERE e.complaint_id = i.complaint_id);
END;
GO

-- The list view shows only the last 4 digits; the encrypted number stays in dbo.complaint
CREATE OR ALTER VIEW dbo.vw_complaint_list
AS
SELECT c.complaint_id, c.ticket_no, c.received_at, c.due_at,
       c.status_code, s.name_en AS status_name, s.is_open,
       c.priority_code, p.name_en AS priority_name, p.level AS priority_level,
       c.category_code, cat.name_en AS category_name, cat.name_mr AS category_name_mr,
       c.department_code, d.name_en AS department_name,
       c.geo_code, g.name_en AS place_name, g.name_mr AS place_name_mr,
       w.ward_code, wg.name_en AS ward_name, wg.name_mr AS ward_name_mr,
       c.source_channel, c.language_code, c.citizen_name, c.citizen_mobile_last4, c.citizen_mobile_hash,
       c.description, c.description_clean,
       c.assigned_user, u.full_name AS assigned_user_name,
       c.assigned_cadre, cd.full_name AS assigned_cadre_name,
       c.resolved_at, c.closed_at, c.resolution_remarks, c.consent_basis, c.anonymised_at,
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

UPDATE dbo.app_setting SET setting_value = '2.5.0' WHERE setting_key = 'schema_version';
GO
