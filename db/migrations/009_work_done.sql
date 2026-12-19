/* =====================================================================
   009 – Work done (beneficiary register)
   Help the MLA office gave a person outside the complaint process: a job
   referral, a government scheme, medical help, admission, a certificate…
   One row per person helped. The mobile is encrypted by the API like the
   complaint mobile (AES-256-GCM, hash for duplicates, last 4 for display).
   contact_consent records whether the person agreed to be contacted by the
   MLA's team later; the full number is only shown when they did.
   Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 009_work_done.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('dbo.work_type') IS NULL
  CREATE TABLE dbo.work_type (
    code       VARCHAR(32)   NOT NULL PRIMARY KEY,
    name_en    NVARCHAR(100) NOT NULL,
    name_mr    NVARCHAR(100) NULL,
    sort_order INT           NOT NULL,
    active     BIT           NOT NULL DEFAULT 1
  );
GO

MERGE dbo.work_type AS t
USING (VALUES
  ('JOB',         N'Job / employment',             N'नोकरी / रोजगार',          10),
  ('SCHEME',      N'Government scheme benefit',    N'शासकीय योजनेचा लाभ',      20),
  ('MEDICAL',     N'Medical help',                 N'वैद्यकीय मदत',             30),
  ('EDUCATION',   N'Education / admission',        N'शिक्षण / प्रवेश',          40),
  ('DOCUMENT',    N'Certificate or document',      N'दाखला / कागदपत्र',         50),
  ('FINANCIAL',   N'Financial assistance',         N'आर्थिक मदत',               60),
  ('OTHER',       N'Other help',                   N'इतर मदत',                  90)
) AS s (code, name_en, name_mr, sort_order)
ON t.code = s.code
WHEN NOT MATCHED THEN INSERT (code, name_en, name_mr, sort_order) VALUES (s.code, s.name_en, s.name_mr, s.sort_order);
GO

IF OBJECT_ID('dbo.work_record') IS NULL
  CREATE TABLE dbo.work_record (
    work_id           INT IDENTITY(1, 1) PRIMARY KEY,
    work_type         VARCHAR(32)    NOT NULL REFERENCES dbo.work_type(code),
    person_name       NVARCHAR(120)  NOT NULL,
    person_mobile     VARCHAR(200)   NULL,       -- encrypted by the API
    mobile_hash       VARBINARY(32)  NULL,
    mobile_last4      CHAR(4)        NULL,
    geo_code          VARCHAR(40)    NOT NULL REFERENCES dbo.geo_node(code),
    description       NVARCHAR(1000) NOT NULL,
    work_date         DATE           NOT NULL,
    contact_consent   BIT            NOT NULL DEFAULT 0,
    created_by        VARCHAR(20)    NULL REFERENCES dbo.app_user(code),
    created_at        DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
    updated_at        DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME()
  );
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_work_record_date')
  CREATE INDEX ix_work_record_date ON dbo.work_record(work_date DESC) INCLUDE (geo_code, work_type);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_work_record_mobile_hash')
  CREATE INDEX ix_work_record_mobile_hash ON dbo.work_record(mobile_hash) WHERE mobile_hash IS NOT NULL;
GO

UPDATE dbo.app_setting SET setting_value = '2.8.0' WHERE setting_key = 'schema_version';
GO
