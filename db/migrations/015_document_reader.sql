/* =====================================================================
   015 – Document reader: PDFs to checked data
   - dbo.doc_batch / doc_page / doc_record: an uploaded PDF, each page as it
     was read (text layer, legacy-font text or picture), and each record
     found on it with the problems the checks raised. Records of voter rolls
     and plain tables hold personal data, so the API stores them encrypted
     (pii.seal_json), like import rows.
   - double_check: every picture is read twice (at two resolutions); a
     field the two readings disagree on is flagged for a person to check.
   - Document types: VOTER_ROLL (electoral roll part), FORM20 (booth-wise
     result sheet), TABLE (any table, exported to Excel only).
   - dbo.booth_result / dbo.booth_candidate_votes: Form 20 saved against an
     election in dbo.election (postal ballots as booth 0).
   - campaign.elector: the voter roll, in its own schema. It is campaign
     data: never joined with complaints, Work done, events or Super Data
     (tracker task P02). Only roles with campaign.view see or load it.
   - Permissions: documents.read (upload and check PDFs) for ADMIN, MLA, PA,
     OFFICE_HEAD; campaign.view for ADMIN, MLA, PA.
   Run 014 first. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 015_document_reader.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('dbo.doc_batch') IS NULL
  CREATE TABLE dbo.doc_batch (
    batch_id     INT IDENTITY(1,1) PRIMARY KEY,
    file_name    NVARCHAR(260)  NOT NULL,
    stored_name  VARCHAR(100)   NOT NULL,
    doc_type     VARCHAR(12)    NOT NULL CONSTRAINT ck_doc_batch_type CHECK (doc_type IN ('VOTER_ROLL', 'FORM20', 'TABLE')),
    page_count   INT            NOT NULL,
    status       VARCHAR(10)    NOT NULL DEFAULT 'UPLOADED'
                 CONSTRAINT ck_doc_batch_status CHECK (status IN ('UPLOADED', 'READING', 'READ', 'STOPPED', 'SAVED')),
    election_id  INT            NULL REFERENCES dbo.election(election_id),
    tokens_in    INT            NOT NULL DEFAULT 0,
    tokens_out   INT            NOT NULL DEFAULT 0,
    cost_inr     DECIMAL(10,2)  NOT NULL DEFAULT 0,
    saved_rows   INT            NULL,
    error        NVARCHAR(500)  NULL,
    uploaded_by  VARCHAR(20)    NOT NULL REFERENCES dbo.app_user(code),
    created_at   DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
    finished_at  DATETIME2(0)   NULL,
    saved_at     DATETIME2(0)   NULL
  );
GO
IF COL_LENGTH('dbo.doc_batch', 'double_check') IS NULL
  ALTER TABLE dbo.doc_batch ADD double_check BIT NOT NULL CONSTRAINT df_doc_batch_double DEFAULT 0;
GO
-- Result of the checks over the whole document (gaps, totals, comparison with the election result)
IF COL_LENGTH('dbo.doc_batch', 'summary') IS NULL
  ALTER TABLE dbo.doc_batch ADD summary NVARCHAR(MAX) NULL
    CONSTRAINT ck_doc_batch_summary CHECK (summary IS NULL OR ISJSON(summary) = 1);
GO

IF OBJECT_ID('dbo.doc_page') IS NULL
  CREATE TABLE dbo.doc_page (
    batch_id   INT            NOT NULL REFERENCES dbo.doc_batch(batch_id) ON DELETE CASCADE,
    page_no    INT            NOT NULL,
    route      VARCHAR(8)     NOT NULL CONSTRAINT ck_doc_page_route CHECK (route IN ('TEXT', 'LEGACY', 'IMAGE')),
    status     VARCHAR(8)     NOT NULL DEFAULT 'PENDING'
               CONSTRAINT ck_doc_page_status CHECK (status IN ('PENDING', 'DONE', 'FAILED')),
    kind       VARCHAR(8)     NULL,          -- COVER, DATA, OTHER (as the model saw the page)
    header     NVARCHAR(MAX)  NULL CONSTRAINT ck_doc_page_header CHECK (header IS NULL OR ISJSON(header) = 1),
    provider   NVARCHAR(150)  NULL,
    tries      INT            NOT NULL DEFAULT 0,
    error      NVARCHAR(500)  NULL,
    read_at    DATETIME2(0)   NULL,
    CONSTRAINT pk_doc_page PRIMARY KEY (batch_id, page_no)
  );
GO

IF OBJECT_ID('dbo.doc_record') IS NULL
  CREATE TABLE dbo.doc_record (
    record_id  INT IDENTITY(1,1) PRIMARY KEY,
    batch_id   INT            NOT NULL REFERENCES dbo.doc_batch(batch_id) ON DELETE CASCADE,
    page_no    INT            NOT NULL,
    seq        INT            NOT NULL,
    data       NVARCHAR(MAX)  NOT NULL CONSTRAINT ck_doc_record_data CHECK (ISJSON(data) = 1),
    problems   NVARCHAR(MAX)  NULL CONSTRAINT ck_doc_record_problems CHECK (problems IS NULL OR ISJSON(problems) = 1),
    -- CHECK: has problems, not yet looked at; OK: fine or accepted; EDITED: corrected by hand; SKIP: leave out
    status     VARCHAR(8)     NOT NULL CONSTRAINT ck_doc_record_status CHECK (status IN ('CHECK', 'OK', 'EDITED', 'SKIP')),
    edited_by  VARCHAR(20)    NULL REFERENCES dbo.app_user(code),
    edited_at  DATETIME2(0)   NULL
  );
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_doc_record_batch')
  CREATE INDEX ix_doc_record_batch ON dbo.doc_record (batch_id, page_no, seq);
GO

-- Form 20: one row per polling station as printed (auxiliary booths such as 123A; postal ballots as POSTAL),
-- votes per candidate as in dbo.election_candidate
IF OBJECT_ID('dbo.booth_result') IS NULL
  CREATE TABLE dbo.booth_result (
    election_id   INT            NOT NULL REFERENCES dbo.election(election_id),
    booth_no      VARCHAR(10)    NOT NULL,
    sort_no       INT            NOT NULL,
    booth_name    NVARCHAR(200)  NULL,
    total_valid   INT            NULL,
    rejected      INT            NULL,
    nota          INT            NULL,
    total_votes   INT            NULL,
    tendered      INT            NULL,
    source_batch  INT            NULL REFERENCES dbo.doc_batch(batch_id),
    CONSTRAINT pk_booth_result PRIMARY KEY (election_id, booth_no)
  );
GO
IF OBJECT_ID('dbo.booth_candidate_votes') IS NULL
  CREATE TABLE dbo.booth_candidate_votes (
    election_id  INT          NOT NULL,
    booth_no     VARCHAR(10)  NOT NULL,
    position     INT  NOT NULL,
    votes        INT  NOT NULL,
    CONSTRAINT pk_booth_candidate_votes PRIMARY KEY (election_id, booth_no, position),
    CONSTRAINT fk_bcv_booth FOREIGN KEY (election_id, booth_no)
      REFERENCES dbo.booth_result (election_id, booth_no) ON DELETE CASCADE,
    CONSTRAINT fk_bcv_candidate FOREIGN KEY (election_id, position)
      REFERENCES dbo.election_candidate (election_id, position)
  );
GO

IF SCHEMA_ID('campaign') IS NULL EXEC('CREATE SCHEMA campaign');
GO
IF OBJECT_ID('campaign.elector') IS NULL
  CREATE TABLE campaign.elector (
    ac_no          INT            NOT NULL,
    part_no        INT            NOT NULL,
    serial_no      INT            NOT NULL,
    epic_no        VARCHAR(20)    NULL,
    full_name      NVARCHAR(150)  NOT NULL,
    relation       VARCHAR(8)     NULL CONSTRAINT ck_elector_relation CHECK (relation IN ('FATHER', 'HUSBAND', 'MOTHER', 'OTHER')),
    relative_name  NVARCHAR(150)  NULL,
    house_no       NVARCHAR(40)   NULL,
    age            INT            NULL,
    gender         CHAR(1)        NULL CONSTRAINT ck_elector_gender CHECK (gender IN ('M', 'F', 'T')),
    section_name   NVARCHAR(200)  NULL,
    source_batch   INT            NOT NULL REFERENCES dbo.doc_batch(batch_id),
    loaded_at      DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_elector PRIMARY KEY (ac_no, part_no, serial_no)
  );
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_elector_epic')
  CREATE INDEX ix_elector_epic ON campaign.elector (epic_no);
GO

IF NOT EXISTS (SELECT 1 FROM dbo.permission WHERE code = 'documents.read')
  INSERT INTO dbo.permission (code, description) VALUES ('documents.read', N'Upload PDFs, read them into data and check the result');
IF NOT EXISTS (SELECT 1 FROM dbo.permission WHERE code = 'campaign.view')
  INSERT INTO dbo.permission (code, description) VALUES ('campaign.view', N'See and load campaign data (voter rolls); kept apart from complaints');
INSERT INTO dbo.role_permission (role_code, permission_code)
SELECT r.code, p.code
FROM dbo.role r CROSS JOIN dbo.permission p
WHERE ((r.code IN ('ADMIN', 'MLA', 'PA', 'OFFICE_HEAD') AND p.code = 'documents.read')
    OR (r.code IN ('ADMIN', 'MLA', 'PA') AND p.code = 'campaign.view'))
  AND NOT EXISTS (SELECT 1 FROM dbo.role_permission x WHERE x.role_code = r.code AND x.permission_code = p.code);
GO

UPDATE dbo.app_setting SET setting_value = '2.14.0' WHERE setting_key = 'schema_version';
GO
