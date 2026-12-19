
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET ARITHABORT ON;
GO
/* =====================================================================
   POLITEX – MVP database (SQL Server 2019+)
   Constituency: 217 – Sangamner. Contains only verified public data; see dbo.data_source.
   Masters, grievance tracking, import / text cleaning, ward map, alerts.
   ===================================================================== */

-- ------------------------------------------------------------ settings
CREATE TABLE dbo.app_setting (
  setting_key   VARCHAR(64)    NOT NULL PRIMARY KEY,
  setting_value NVARCHAR(400)  NOT NULL,
  description   NVARCHAR(400)  NULL
);

CREATE TABLE dbo.constituency (
  code            VARCHAR(32)   NOT NULL PRIMARY KEY,
  ac_number       INT           NOT NULL,
  name_en         NVARCHAR(200) NOT NULL,
  name_hi         NVARCHAR(200) NULL,
  name_mr         NVARCHAR(200) NULL,
  district_en     NVARCHAR(100) NOT NULL,
  district_mr     NVARCHAR(100) NULL,
  lok_sabha       NVARCHAR(100) NULL,
  state           NVARCHAR(100) NOT NULL,
  reservation     NVARCHAR(20)  NULL,
  mla_name        NVARCHAR(200) NULL,
  office_address  NVARCHAR(400) NULL,
  office_phone    VARCHAR(32)   NULL,
  active          BIT           NOT NULL DEFAULT 1,
  created_at      DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME(),
  updated_at      DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME()
);

CREATE TABLE dbo.language (
  code         VARCHAR(8)    NOT NULL PRIMARY KEY,
  name_en      NVARCHAR(50)  NOT NULL,
  name_hi      NVARCHAR(50)  NULL,
  name_mr      NVARCHAR(50)  NULL,
  script       VARCHAR(20)   NOT NULL,
  native_name  NVARCHAR(50)  NOT NULL,
  active       BIT           NOT NULL DEFAULT 1,
  updated_at   DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME()
);

-- ------------------------------------------------------------ geography
CREATE TABLE dbo.geo_level (
  code       VARCHAR(20)  NOT NULL PRIMARY KEY,
  label      NVARCHAR(60) NOT NULL,
  sort_order INT          NOT NULL,
  is_ward    BIT          NOT NULL DEFAULT 0   -- level used as "ward" on dashboards and the map
);

CREATE TABLE dbo.geo_level_child (
  parent_level VARCHAR(20) NOT NULL REFERENCES dbo.geo_level(code),
  child_level  VARCHAR(20) NOT NULL REFERENCES dbo.geo_level(code),
  PRIMARY KEY (parent_level, child_level)
);

CREATE TABLE dbo.geo_node (
  code              VARCHAR(40)    NOT NULL PRIMARY KEY,
  level_code        VARCHAR(20)    NOT NULL REFERENCES dbo.geo_level(code),
  parent_code       VARCHAR(40)    NULL REFERENCES dbo.geo_node(code),
  name_en           NVARCHAR(200)  NOT NULL,
  name_hi           NVARCHAR(200)  NULL,
  name_mr           NVARCHAR(200)  NULL,
  lgd_code          VARCHAR(20)    NULL,
  census_code       VARCHAR(20)    NULL,
  ec_code           VARCHAR(32)    NULL,
  voter_count       INT            NULL,
  latitude          DECIMAL(9,6)   NULL,
  longitude         DECIMAL(9,6)   NULL,
  boundary_geojson  NVARCHAR(MAX)  NULL,   -- GeoJSON Polygon/MultiPolygon for the ward map
  source_id         INT            NULL,   -- dbo.data_source the record came from
  active            BIT            NOT NULL DEFAULT 1,
  created_at        DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
  updated_at        DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
  CONSTRAINT ck_geo_node_geojson CHECK (boundary_geojson IS NULL OR ISJSON(boundary_geojson) = 1)
);
CREATE INDEX ix_geo_node_parent ON dbo.geo_node(parent_code);
CREATE INDEX ix_geo_node_level  ON dbo.geo_node(level_code);

-- Spellings used to match free text (imports) to a geography node
CREATE TABLE dbo.geo_alias (
  alias_id   INT IDENTITY(1,1) PRIMARY KEY,
  geo_code   VARCHAR(40)   NOT NULL REFERENCES dbo.geo_node(code),
  alias      NVARCHAR(200) NOT NULL,
  lang_code  VARCHAR(8)    NULL REFERENCES dbo.language(code),
  CONSTRAINT uq_geo_alias UNIQUE (alias, geo_code)
);

-- ------------------------------------------------------------ offices and workflow masters
CREATE TABLE dbo.department (
  code            VARCHAR(32)   NOT NULL PRIMARY KEY,
  name_en         NVARCHAR(200) NOT NULL,
  name_hi         NVARCHAR(200) NULL,
  name_mr         NVARCHAR(200) NULL,
  head_designation NVARCHAR(100) NULL,
  head_name       NVARCHAR(100) NULL,
  email           VARCHAR(120)  NULL,
  phone           VARCHAR(32)   NULL,
  active          BIT           NOT NULL DEFAULT 1,
  updated_at      DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME()
);

CREATE TABLE dbo.priority (
  code       VARCHAR(20)  NOT NULL PRIMARY KEY,
  name_en    NVARCHAR(50) NOT NULL,
  name_hi    NVARCHAR(50) NULL,
  name_mr    NVARCHAR(50) NULL,
  level      INT          NOT NULL,
  sla_hours  INT          NOT NULL,
  active     BIT          NOT NULL DEFAULT 1,
  updated_at DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME()
);

CREATE TABLE dbo.complaint_category (
  code                VARCHAR(32)   NOT NULL PRIMARY KEY,
  name_en             NVARCHAR(150) NOT NULL,
  name_hi             NVARCHAR(150) NULL,
  name_mr             NVARCHAR(150) NULL,
  default_department  VARCHAR(32)   NOT NULL REFERENCES dbo.department(code),
  default_priority    VARCHAR(20)   NOT NULL REFERENCES dbo.priority(code),
  keywords            NVARCHAR(500) NULL,   -- comma-separated, en/mr/hi, for auto-categorising imports
  active              BIT           NOT NULL DEFAULT 1,
  updated_at          DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME()
);

CREATE TABLE dbo.complaint_status (
  code       VARCHAR(20)  NOT NULL PRIMARY KEY,
  name_en    NVARCHAR(80) NOT NULL,
  name_hi    NVARCHAR(80) NULL,
  name_mr    NVARCHAR(80) NULL,
  sort_order INT          NOT NULL,
  is_open    BIT          NOT NULL,   -- counts as "open" on dashboards
  is_final   BIT          NOT NULL,
  active     BIT          NOT NULL DEFAULT 1
);

CREATE TABLE dbo.complaint_status_transition (
  from_status VARCHAR(20) NOT NULL REFERENCES dbo.complaint_status(code),
  to_status   VARCHAR(20) NOT NULL REFERENCES dbo.complaint_status(code),
  PRIMARY KEY (from_status, to_status)
);

CREATE TABLE dbo.source_channel (
  code     VARCHAR(20)  NOT NULL PRIMARY KEY,
  name_en  NVARCHAR(60) NOT NULL,
  name_mr  NVARCHAR(60) NULL,
  active   BIT          NOT NULL DEFAULT 1
);

-- ------------------------------------------------------------ people
CREATE TABLE dbo.permission (
  code        VARCHAR(40)   NOT NULL PRIMARY KEY,
  description NVARCHAR(200) NOT NULL
);

CREATE TABLE dbo.role (
  code       VARCHAR(20)  NOT NULL PRIMARY KEY,
  name_en    NVARCHAR(80) NOT NULL,
  active     BIT          NOT NULL DEFAULT 1,
  updated_at DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME()
);

CREATE TABLE dbo.role_permission (
  role_code       VARCHAR(20) NOT NULL REFERENCES dbo.role(code),
  permission_code VARCHAR(40) NOT NULL REFERENCES dbo.permission(code),
  PRIMARY KEY (role_code, permission_code)
);

CREATE TABLE dbo.app_user (
  code           VARCHAR(20)   NOT NULL PRIMARY KEY,
  full_name      NVARCHAR(120) NOT NULL,
  email          VARCHAR(120)  NOT NULL UNIQUE,
  mobile         VARCHAR(15)   NULL,
  role_code      VARCHAR(20)   NOT NULL REFERENCES dbo.role(code),
  password_hash  VARCHAR(255)  NULL,   -- set by the backend on first login / invite; never stored in clear
  last_login_at  DATETIME2(0)  NULL,
  active         BIT           NOT NULL DEFAULT 1,
  updated_at     DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME()
);

CREATE TABLE dbo.cadre (
  code         VARCHAR(20)   NOT NULL PRIMARY KEY,
  full_name    NVARCHAR(120) NOT NULL,
  designation  NVARCHAR(60)  NOT NULL,
  zp_group     VARCHAR(40)   NULL REFERENCES dbo.geo_node(code),
  ps_gan       VARCHAR(40)   NULL REFERENCES dbo.geo_node(code),
  gp           VARCHAR(40)   NULL REFERENCES dbo.geo_node(code),
  booth        VARCHAR(40)   NULL REFERENCES dbo.geo_node(code),
  mobile       VARCHAR(15)   NULL,
  joined_on    DATE          NULL,
  active       BIT           NOT NULL DEFAULT 1,
  updated_at   DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME()
);

-- ------------------------------------------------------------ ingestion
CREATE TABLE dbo.import_batch (
  batch_id       INT IDENTITY(1,1) PRIMARY KEY,
  file_name      NVARCHAR(260) NOT NULL,
  file_type      VARCHAR(10)   NOT NULL,          -- csv, xlsx, manual
  source_channel VARCHAR(20)   NULL REFERENCES dbo.source_channel(code),
  encoding       VARCHAR(30)   NULL,              -- detected: utf-8, utf-16, windows-1252, krutidev …
  column_mapping NVARCHAR(MAX) NULL CHECK (column_mapping IS NULL OR ISJSON(column_mapping) = 1),
  uploaded_by    VARCHAR(20)   NULL REFERENCES dbo.app_user(code),
  status         VARCHAR(20)   NOT NULL DEFAULT 'PENDING'
                 CHECK (status IN ('PENDING','VALIDATED','IMPORTED','PARTIAL','FAILED')),
  total_rows     INT           NOT NULL DEFAULT 0,
  imported_rows  INT           NOT NULL DEFAULT 0,
  duplicate_rows INT           NOT NULL DEFAULT 0,
  failed_rows    INT           NOT NULL DEFAULT 0,
  started_at     DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME(),
  finished_at    DATETIME2(0)  NULL
);

CREATE TABLE dbo.import_row (
  row_id        BIGINT IDENTITY(1,1) PRIMARY KEY,
  batch_id      INT            NOT NULL REFERENCES dbo.import_batch(batch_id),
  line_no       INT            NOT NULL,
  raw_data      NVARCHAR(MAX)  NOT NULL CHECK (ISJSON(raw_data) = 1),
  cleaned_data  NVARCHAR(MAX)  NULL CHECK (cleaned_data IS NULL OR ISJSON(cleaned_data) = 1),
  status        VARCHAR(20)    NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING','IMPORTED','DUPLICATE','FAILED','SKIPPED')),
  error_message NVARCHAR(500)  NULL,
  complaint_id  INT            NULL
);
CREATE INDEX ix_import_row_batch ON dbo.import_row(batch_id, status);

-- Find/replace rules applied when cleaning Marathi/Hindi text (in order)
CREATE TABLE dbo.text_cleaning_rule (
  rule_id     INT IDENTITY(1,1) PRIMARY KEY,
  sort_order  INT           NOT NULL,
  rule_type   VARCHAR(20)   NOT NULL CHECK (rule_type IN ('REPLACE','REMOVE','SPELLING')),
  find_text   NVARCHAR(100) NOT NULL,
  replace_with NVARCHAR(100) NOT NULL DEFAULT N'',
  description NVARCHAR(200) NOT NULL,
  active      BIT           NOT NULL DEFAULT 1
);

-- ------------------------------------------------------------ grievances
CREATE TABLE dbo.complaint (
  complaint_id        INT IDENTITY(1,1) PRIMARY KEY,
  ticket_no           AS (CASE WHEN complaint_id < 10000
                               THEN 'CMP-' + RIGHT('0000' + CAST(complaint_id AS VARCHAR(10)), 4)
                               ELSE 'CMP-' + CAST(complaint_id AS VARCHAR(10)) END) PERSISTED,
  category_code       VARCHAR(32)    NOT NULL REFERENCES dbo.complaint_category(code),
  department_code     VARCHAR(32)    NOT NULL REFERENCES dbo.department(code),
  priority_code       VARCHAR(20)    NOT NULL REFERENCES dbo.priority(code),
  status_code         VARCHAR(20)    NOT NULL DEFAULT 'NEW' REFERENCES dbo.complaint_status(code),
  geo_code            VARCHAR(40)    NULL REFERENCES dbo.geo_node(code),   -- village / prabhag / booth
  location_text       NVARCHAR(300)  NULL,          -- place as written by the citizen
  source_channel      VARCHAR(20)    NOT NULL DEFAULT 'WALK_IN' REFERENCES dbo.source_channel(code),
  language_code       VARCHAR(8)     NULL REFERENCES dbo.language(code),
  citizen_name        NVARCHAR(120)  NULL,
  citizen_mobile      VARCHAR(15)    NULL,
  citizen_address     NVARCHAR(300)  NULL,
  description         NVARCHAR(2000) NOT NULL,      -- as received
  description_clean   NVARCHAR(2000) NULL,          -- after dbo.fn_clean_indic_text
  received_at         DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
  due_at              DATETIME2(0)   NULL,          -- received_at + priority SLA (trigger fills it)
  assigned_user       VARCHAR(20)    NULL REFERENCES dbo.app_user(code),
  assigned_cadre      VARCHAR(20)    NULL REFERENCES dbo.cadre(code),
  dept_reference_no   NVARCHAR(60)   NULL,          -- inward / reference number at the department
  resolved_at         DATETIME2(0)   NULL,
  closed_at           DATETIME2(0)   NULL,
  resolution_remarks  NVARCHAR(1000) NULL,
  import_batch_id     INT            NULL REFERENCES dbo.import_batch(batch_id),
  dedupe_hash         VARBINARY(32)  NULL,          -- SHA-256 of mobile + category + cleaned text
  created_by          VARCHAR(20)    NULL REFERENCES dbo.app_user(code),
  created_at          DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
  updated_at          DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
  row_version         ROWVERSION,
  CONSTRAINT uq_complaint_ticket UNIQUE (ticket_no),
  CONSTRAINT ck_complaint_desc CHECK (LEN(description) >= 10)
);
CREATE INDEX ix_complaint_status   ON dbo.complaint(status_code, due_at);
CREATE INDEX ix_complaint_geo      ON dbo.complaint(geo_code, received_at);
CREATE INDEX ix_complaint_category ON dbo.complaint(category_code, received_at);
CREATE INDEX ix_complaint_dedupe   ON dbo.complaint(dedupe_hash) WHERE dedupe_hash IS NOT NULL;

ALTER TABLE dbo.import_row ADD CONSTRAINT fk_import_row_complaint
  FOREIGN KEY (complaint_id) REFERENCES dbo.complaint(complaint_id);

CREATE TABLE dbo.complaint_event (
  event_id     BIGINT IDENTITY(1,1) PRIMARY KEY,
  complaint_id INT            NOT NULL REFERENCES dbo.complaint(complaint_id),
  event_type   VARCHAR(20)    NOT NULL
               CHECK (event_type IN ('CREATED','STATUS_CHANGE','ASSIGNED','NOTE','FOLLOW_UP','CALL','IMPORTED')),
  from_status  VARCHAR(20)    NULL REFERENCES dbo.complaint_status(code),
  to_status    VARCHAR(20)    NULL REFERENCES dbo.complaint_status(code),
  note         NVARCHAR(1000) NULL,
  created_by   VARCHAR(20)    NULL REFERENCES dbo.app_user(code),
  created_at   DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME()
);
CREATE INDEX ix_complaint_event ON dbo.complaint_event(complaint_id, created_at);

CREATE TABLE dbo.complaint_attachment (
  attachment_id INT IDENTITY(1,1) PRIMARY KEY,
  complaint_id  INT            NOT NULL REFERENCES dbo.complaint(complaint_id),
  file_name     NVARCHAR(260)  NOT NULL,
  content_type  VARCHAR(100)   NOT NULL,
  size_bytes    BIGINT         NOT NULL,
  storage_path  NVARCHAR(500)  NOT NULL,   -- file store path / blob key, not the bytes
  uploaded_by   VARCHAR(20)    NULL REFERENCES dbo.app_user(code),
  uploaded_at   DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME()
);

-- ------------------------------------------------------------ alerting
CREATE TABLE dbo.alert_rule (
  code           VARCHAR(40)   NOT NULL PRIMARY KEY,
  name_en        NVARCHAR(120) NOT NULL,
  rule_type      VARCHAR(20)   NOT NULL CHECK (rule_type IN ('RISING_COUNT','SLA_BREACH','STALE_STATUS')),
  window_days    INT           NULL,     -- RISING_COUNT: compare last N days with the N days before
  threshold_pct  INT           NULL,     -- RISING_COUNT: % increase that raises an alert
  min_count      INT           NULL,     -- RISING_COUNT: ignore wards with fewer complaints than this
  stale_days     INT           NULL,     -- STALE_STATUS: days without any event
  severity       VARCHAR(10)   NOT NULL CHECK (severity IN ('critical','warning','info')),
  active         BIT           NOT NULL DEFAULT 1
);

CREATE TABLE dbo.alert (
  alert_id         INT IDENTITY(1,1) PRIMARY KEY,
  rule_code        VARCHAR(40)    NOT NULL REFERENCES dbo.alert_rule(code),
  severity         VARCHAR(10)    NOT NULL,
  title            NVARCHAR(200)  NOT NULL,
  detail           NVARCHAR(500)  NULL,
  geo_code         VARCHAR(40)    NULL REFERENCES dbo.geo_node(code),
  category_code    VARCHAR(32)    NULL REFERENCES dbo.complaint_category(code),
  complaint_id     INT            NULL REFERENCES dbo.complaint(complaint_id),
  metric_value     DECIMAL(10,2)  NULL,
  baseline_value   DECIMAL(10,2)  NULL,
  raised_at        DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
  acknowledged_by  VARCHAR(20)    NULL REFERENCES dbo.app_user(code),
  acknowledged_at  DATETIME2(0)   NULL,
  resolved_at      DATETIME2(0)   NULL
);
CREATE INDEX ix_alert_open ON dbo.alert(resolved_at, severity, raised_at);

-- ------------------------------------------------------------ audit
CREATE TABLE dbo.audit_log (
  audit_id    BIGINT IDENTITY(1,1) PRIMARY KEY,
  table_name  VARCHAR(64)    NOT NULL,
  record_key  VARCHAR(64)    NOT NULL,
  action      VARCHAR(10)    NOT NULL CHECK (action IN ('INSERT','UPDATE','DELETE','IMPORT')),
  changes     NVARCHAR(MAX)  NULL CHECK (changes IS NULL OR ISJSON(changes) = 1),
  user_code   VARCHAR(20)    NULL,
  created_at  DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME()
);
GO

-- =====================================================================
-- Functions
-- =====================================================================

/* Cleans Marathi / Hindi / English text from office registers:
   Devanagari digits -> 0-9, removes zero-width space / BOM / soft hyphen,
   NBSP and tabs -> space, danda spacing, collapses repeated spaces, trims,
   then applies dbo.text_cleaning_rule. ZWJ/ZWNJ (U+200D/U+200C) are KEPT:
   Marathi uses them (e.g. eyelash ra in र्‍य). */
CREATE OR ALTER FUNCTION dbo.fn_clean_indic_text (@s NVARCHAR(4000))
RETURNS NVARCHAR(4000)
AS
BEGIN
  IF @s IS NULL RETURN NULL;
  SET @s = TRANSLATE(@s, N'०१२३४५६७८९', N'0123456789');
  SET @s = REPLACE(@s, NCHAR(8203), N'');   -- zero-width space
  SET @s = REPLACE(@s, NCHAR(65279), N'');  -- BOM
  SET @s = REPLACE(@s, NCHAR(173), N'');    -- soft hyphen
  SET @s = REPLACE(@s, NCHAR(160), N' ');   -- NBSP
  SET @s = REPLACE(@s, NCHAR(9), N' ');
  SET @s = REPLACE(REPLACE(@s, NCHAR(13), N' '), NCHAR(10), N' ');
  SELECT @s = REPLACE(@s, r.find_text, r.replace_with)
  FROM dbo.text_cleaning_rule r
  WHERE r.active = 1
  ORDER BY r.sort_order;
  WHILE CHARINDEX(N'  ', @s) > 0 SET @s = REPLACE(@s, N'  ', N' ');
  SET @s = REPLACE(@s, N' ।', N'।');
  RETURN LTRIM(RTRIM(@s));
END;
GO

/* Mobile numbers -> 10 digits (drops +91 / 0 prefix, spaces, Devanagari digits). NULL if invalid. */
CREATE OR ALTER FUNCTION dbo.fn_clean_mobile (@s NVARCHAR(40))
RETURNS VARCHAR(15)
AS
BEGIN
  IF @s IS NULL RETURN NULL;
  DECLARE @d VARCHAR(40) = '', @i INT = 1, @c NCHAR(1);
  SET @s = TRANSLATE(@s, N'०१२३४५६७८९', N'0123456789');
  WHILE @i <= LEN(@s)
  BEGIN
    SET @c = SUBSTRING(@s, @i, 1);
    IF @c LIKE N'[0-9]' SET @d += CAST(@c AS VARCHAR(1));
    SET @i += 1;
  END;
  IF LEN(@d) = 12 AND LEFT(@d, 2) = '91' SET @d = RIGHT(@d, 10);
  IF LEN(@d) = 11 AND LEFT(@d, 1) = '0'  SET @d = RIGHT(@d, 10);
  RETURN CASE WHEN LEN(@d) = 10 AND LEFT(@d, 1) IN ('6','7','8','9') THEN @d END;
END;
GO

/* Ward for a geography node: nearest ancestor-or-self whose level is a ward level
   (prabhag in the town, Gram Panchayat in villages). */
CREATE OR ALTER FUNCTION dbo.fn_geo_ward (@code VARCHAR(40))
RETURNS TABLE
AS
RETURN
  WITH up AS (
    SELECT g.code, g.parent_code, g.level_code, 0 AS depth FROM dbo.geo_node g WHERE g.code = @code
    UNION ALL
    SELECT p.code, p.parent_code, p.level_code, up.depth + 1
    FROM dbo.geo_node p JOIN up ON p.code = up.parent_code
  )
  SELECT TOP 1 up.code AS ward_code
  FROM up JOIN dbo.geo_level l ON l.code = up.level_code AND l.is_ward = 1
  ORDER BY up.depth;
GO

/* Matches free text (e.g. "Ashvi Khurd", "आश्वी खु.") to a geography node via names and aliases. */
CREATE OR ALTER FUNCTION dbo.fn_match_geo (@text NVARCHAR(300))
RETURNS TABLE
AS
RETURN
  SELECT TOP 1 m.geo_code, m.matched_on
  FROM (
    SELECT a.geo_code, a.alias AS matched_on, LEN(a.alias) AS weight
    FROM dbo.geo_alias a
    WHERE dbo.fn_clean_indic_text(@text) LIKE N'%' + a.alias + N'%'
  ) m
  JOIN dbo.geo_node g ON g.code = m.geo_code
  JOIN dbo.geo_level l ON l.code = g.level_code
  ORDER BY m.weight DESC, l.sort_order DESC;
GO

-- =====================================================================
-- Trigger: SLA due date + cleaned text + first timeline event
-- =====================================================================
CREATE OR ALTER TRIGGER dbo.trg_complaint_insert ON dbo.complaint
AFTER INSERT
AS
BEGIN
  SET NOCOUNT ON;
  UPDATE c SET
    due_at            = COALESCE(c.due_at, DATEADD(HOUR, p.sla_hours, c.received_at)),
    description_clean = COALESCE(c.description_clean, dbo.fn_clean_indic_text(c.description)),
    citizen_mobile    = COALESCE(dbo.fn_clean_mobile(c.citizen_mobile), c.citizen_mobile)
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

-- =====================================================================
-- Procedures
-- =====================================================================

/* Moves a complaint to a new status if the workflow allows it, and logs the event. */
CREATE OR ALTER PROCEDURE dbo.usp_complaint_change_status
  @complaint_id INT,
  @to_status    VARCHAR(20),
  @user_code    VARCHAR(20) = NULL,
  @note         NVARCHAR(1000) = NULL
AS
BEGIN
  SET NOCOUNT ON; SET XACT_ABORT ON;
  DECLARE @from VARCHAR(20) = (SELECT status_code FROM dbo.complaint WHERE complaint_id = @complaint_id);
  IF @from IS NULL THROW 50001, 'Complaint not found.', 1;
  IF NOT EXISTS (SELECT 1 FROM dbo.complaint_status_transition WHERE from_status = @from AND to_status = @to_status)
    THROW 50002, 'This status change is not allowed by the workflow.', 1;

  BEGIN TRAN;
    UPDATE dbo.complaint SET
      status_code = @to_status,
      resolved_at = CASE WHEN @to_status = 'RESOLVED' THEN SYSUTCDATETIME() ELSE resolved_at END,
      closed_at   = CASE WHEN @to_status IN ('CLOSED','OUT_OF_SCOPE') THEN SYSUTCDATETIME() ELSE closed_at END,
      resolution_remarks = CASE WHEN @to_status IN ('RESOLVED','CLOSED','OUT_OF_SCOPE') AND @note IS NOT NULL
                                THEN @note ELSE resolution_remarks END,
      updated_at  = SYSUTCDATETIME()
    WHERE complaint_id = @complaint_id;

    INSERT INTO dbo.complaint_event (complaint_id, event_type, from_status, to_status, note, created_by)
    VALUES (@complaint_id, 'STATUS_CHANGE', @from, @to_status, @note, @user_code);
  COMMIT;
END;
GO

/* Raises alerts. Run every hour from the backend scheduler or a SQL Agent job.
   @as_of lets you replay the rules for a past date (tests, sample data). */
CREATE OR ALTER PROCEDURE dbo.usp_run_alert_rules
  @as_of DATETIME2(0) = NULL
AS
BEGIN
  SET NOCOUNT ON;
  SET @as_of = COALESCE(@as_of, SYSUTCDATETIME());

  -- 1. Rising complaint counts per ward and category
  DECLARE @rule VARCHAR(40), @days INT, @pct INT, @min INT, @sev VARCHAR(10);
  DECLARE rules CURSOR LOCAL FAST_FORWARD FOR
    SELECT code, window_days, threshold_pct, min_count, severity
    FROM dbo.alert_rule WHERE active = 1 AND rule_type = 'RISING_COUNT';
  OPEN rules;
  FETCH NEXT FROM rules INTO @rule, @days, @pct, @min, @sev;
  WHILE @@FETCH_STATUS = 0
  BEGIN
    ;WITH counts AS (
      SELECT w.ward_code, c.category_code,
             SUM(CASE WHEN c.received_at >  DATEADD(DAY, -@days, @as_of) THEN 1 ELSE 0 END) AS cur,
             SUM(CASE WHEN c.received_at <= DATEADD(DAY, -@days, @as_of) THEN 1 ELSE 0 END) AS prev
      FROM dbo.complaint c
      CROSS APPLY dbo.fn_geo_ward(c.geo_code) w
      WHERE c.received_at >  DATEADD(DAY, -2 * @days, @as_of)
        AND c.received_at <= @as_of
      GROUP BY w.ward_code, c.category_code
    )
    INSERT INTO dbo.alert (rule_code, severity, title, detail, geo_code, category_code, metric_value, baseline_value, raised_at)
    SELECT @rule, @sev,
           LEFT(N'Rising complaints: ' + cat.name_en + N' – ' + g.name_en, 200),
           CONCAT(k.cur, N' complaints in the last ', @days, N' days vs ', k.prev,
                  N' in the ', @days, N' days before'),
           k.ward_code, k.category_code, k.cur, k.prev, @as_of
    FROM counts k
    JOIN dbo.geo_node g ON g.code = k.ward_code
    JOIN dbo.complaint_category cat ON cat.code = k.category_code
    WHERE k.cur >= @min
      AND k.cur * 100 >= k.prev * (100 + @pct)
      AND NOT EXISTS (SELECT 1 FROM dbo.alert a
                      WHERE a.rule_code = @rule AND a.geo_code = k.ward_code
                        AND a.category_code = k.category_code AND a.resolved_at IS NULL);
    FETCH NEXT FROM rules INTO @rule, @days, @pct, @min, @sev;
  END;
  CLOSE rules; DEALLOCATE rules;

  -- 2. SLA breached (open complaint past due date)
  INSERT INTO dbo.alert (rule_code, severity, title, detail, geo_code, category_code, complaint_id, metric_value, raised_at)
  SELECT r.code, r.severity,
         LEFT(N'Overdue: ' + c.ticket_no + N' – ' + cat.name_en, 200),
         CONCAT(N'Due ', FORMAT(c.due_at, 'dd MMM yyyy HH:mm'), N', ',
                DATEDIFF(HOUR, c.due_at, @as_of), N' h overdue with ', d.name_en),
         c.geo_code, c.category_code, c.complaint_id, DATEDIFF(HOUR, c.due_at, @as_of), @as_of
  FROM dbo.alert_rule r
  JOIN dbo.complaint c ON c.due_at < @as_of AND c.received_at <= @as_of
  JOIN dbo.complaint_status s ON s.code = c.status_code AND s.is_open = 1
  JOIN dbo.complaint_category cat ON cat.code = c.category_code
  JOIN dbo.department d ON d.code = c.department_code
  WHERE r.active = 1 AND r.rule_type = 'SLA_BREACH'
    AND NOT EXISTS (SELECT 1 FROM dbo.alert a WHERE a.rule_code = r.code AND a.complaint_id = c.complaint_id);

  -- 3. Stale: open complaint with no event for N days
  INSERT INTO dbo.alert (rule_code, severity, title, detail, geo_code, category_code, complaint_id, metric_value, raised_at)
  SELECT r.code, r.severity,
         LEFT(N'No follow-up: ' + c.ticket_no + N' – ' + cat.name_en, 200),
         CONCAT(N'No update for ', DATEDIFF(DAY, ev.last_at, @as_of), N' days (status: ', s.name_en, N')'),
         c.geo_code, c.category_code, c.complaint_id, DATEDIFF(DAY, ev.last_at, @as_of), @as_of
  FROM dbo.alert_rule r
  JOIN dbo.complaint c ON c.received_at <= @as_of
  JOIN dbo.complaint_status s ON s.code = c.status_code AND s.is_open = 1
  JOIN dbo.complaint_category cat ON cat.code = c.category_code
  CROSS APPLY (SELECT MAX(e.created_at) AS last_at FROM dbo.complaint_event e
               WHERE e.complaint_id = c.complaint_id AND e.created_at <= @as_of) ev
  WHERE r.active = 1 AND r.rule_type = 'STALE_STATUS'
    AND ev.last_at < DATEADD(DAY, -r.stale_days, @as_of)
    AND NOT EXISTS (SELECT 1 FROM dbo.alert a WHERE a.rule_code = r.code AND a.complaint_id = c.complaint_id
                    AND a.resolved_at IS NULL);

  -- Close alerts whose complaint is no longer open
  UPDATE a SET resolved_at = @as_of
  FROM dbo.alert a
  JOIN dbo.complaint c ON c.complaint_id = a.complaint_id
  JOIN dbo.complaint_status s ON s.code = c.status_code AND s.is_open = 0
  WHERE a.resolved_at IS NULL;
END;
GO

-- =====================================================================
-- Views for the dashboard, ward map and grievance list
-- =====================================================================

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
       c.resolved_at, c.closed_at, c.resolution_remarks,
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

/* Summary panels: one row */
CREATE OR ALTER VIEW dbo.vw_dashboard_summary
AS
SELECT
  (SELECT COUNT(*) FROM dbo.vw_complaint_list WHERE is_open = 1)                       AS open_complaints,
  (SELECT COUNT(*) FROM dbo.vw_complaint_list WHERE status_code IN ('RESOLVED','CLOSED')) AS resolved_complaints,
  (SELECT COUNT(*) FROM dbo.vw_complaint_list WHERE is_overdue = 1)                    AS overdue_complaints,
  (SELECT COUNT(*) FROM dbo.complaint WHERE received_at >= DATEADD(DAY, -7, SYSUTCDATETIME())) AS received_last_7_days,
  (SELECT COUNT(*) FROM dbo.alert WHERE resolved_at IS NULL)                           AS open_alerts,
  (SELECT COUNT(*) FROM dbo.alert WHERE resolved_at IS NULL AND severity = 'critical') AS critical_alerts;
GO

/* Ward map + ward table: one row per ward with counts and its boundary */
CREATE OR ALTER VIEW dbo.vw_ward_stats
AS
SELECT g.code AS ward_code, g.level_code, g.name_en, g.name_mr, g.name_hi,
       g.latitude, g.longitude, g.boundary_geojson,
       COUNT(c.complaint_id)                                                 AS total_complaints,
       SUM(CASE WHEN c.is_open = 1 THEN 1 ELSE 0 END)                        AS open_complaints,
       SUM(CASE WHEN c.status_code IN ('RESOLVED','CLOSED') THEN 1 ELSE 0 END) AS resolved_complaints,
       SUM(CASE WHEN c.is_overdue = 1 THEN 1 ELSE 0 END)                     AS overdue_complaints,
       SUM(CASE WHEN c.received_at >= DATEADD(DAY, -7, SYSUTCDATETIME()) THEN 1 ELSE 0 END) AS last_7_days,
       SUM(CASE WHEN c.received_at >= DATEADD(DAY, -14, SYSUTCDATETIME())
                 AND c.received_at <  DATEADD(DAY, -7, SYSUTCDATETIME()) THEN 1 ELSE 0 END) AS previous_7_days,
       (SELECT COUNT(*) FROM dbo.alert a WHERE a.geo_code = g.code AND a.resolved_at IS NULL) AS open_alerts
FROM dbo.geo_node g
JOIN dbo.geo_level l ON l.code = g.level_code AND l.is_ward = 1
LEFT JOIN dbo.vw_complaint_list c ON c.ward_code = g.code
GROUP BY g.code, g.level_code, g.name_en, g.name_mr, g.name_hi, g.latitude, g.longitude, g.boundary_geojson;
GO

CREATE OR ALTER VIEW dbo.vw_category_stats
AS
SELECT cat.code AS category_code, cat.name_en, cat.name_mr,
       COUNT(c.complaint_id) AS total_complaints,
       SUM(CASE WHEN c.is_open = 1 THEN 1 ELSE 0 END)    AS open_complaints,
       SUM(CASE WHEN c.is_overdue = 1 THEN 1 ELSE 0 END) AS overdue_complaints
FROM dbo.complaint_category cat
LEFT JOIN dbo.vw_complaint_list c ON c.category_code = cat.code
GROUP BY cat.code, cat.name_en, cat.name_mr;
GO

CREATE OR ALTER VIEW dbo.vw_department_stats
AS
SELECT d.code AS department_code, d.name_en, d.name_mr,
       SUM(CASE WHEN c.is_open = 1 THEN 1 ELSE 0 END)    AS open_complaints,
       SUM(CASE WHEN c.is_overdue = 1 THEN 1 ELSE 0 END) AS overdue_complaints,
       AVG(CASE WHEN c.resolved_at IS NOT NULL
                THEN DATEDIFF(HOUR, c.received_at, c.resolved_at) * 1.0 END) AS avg_hours_to_resolve
FROM dbo.department d
LEFT JOIN dbo.vw_complaint_list c ON c.department_code = d.code
GROUP BY d.code, d.name_en, d.name_mr;
GO

/* Daily trend for the line chart */
CREATE OR ALTER VIEW dbo.vw_complaint_daily
AS
SELECT CAST(received_at AS DATE) AS day,
       COUNT(*) AS received,
       SUM(CASE WHEN resolved_at IS NOT NULL THEN 1 ELSE 0 END) AS since_resolved
FROM dbo.complaint
GROUP BY CAST(received_at AS DATE);
GO


-- =====================================================================
-- Sources and political data (all rows cite a source)
-- =====================================================================
CREATE TABLE dbo.data_source (
  source_id    INT           NOT NULL PRIMARY KEY,
  title        NVARCHAR(300) NOT NULL,
  publisher    NVARCHAR(150) NOT NULL,
  url          NVARCHAR(500) NOT NULL,
  retrieved_on DATE          NOT NULL,
  notes        NVARCHAR(500) NULL
);

ALTER TABLE dbo.geo_node ADD CONSTRAINT fk_geo_node_source FOREIGN KEY (source_id) REFERENCES dbo.data_source(source_id);

CREATE TABLE dbo.party (
  code        VARCHAR(20)   NOT NULL PRIMARY KEY,
  name_en     NVARCHAR(150) NOT NULL,
  name_mr     NVARCHAR(150) NULL,
  is_alliance_member_note NVARCHAR(100) NULL
);

CREATE TABLE dbo.election (
  election_id        INT IDENTITY(1,1) PRIMARY KEY,
  election_type      VARCHAR(2)    NOT NULL CHECK (election_type IN ('AC','PC')),  -- Assembly / Parliament
  constituency_no    INT           NULL,
  constituency_name  NVARCHAR(100) NOT NULL,
  reservation        VARCHAR(10)   NULL,
  year               INT           NOT NULL,
  registered_electors INT          NULL,
  votes_polled       INT           NULL,
  valid_votes        INT           NULL,
  turnout_pct        DECIMAL(5,2)  NULL,
  margin             INT           NULL,
  seats              INT           NOT NULL DEFAULT 1,
  notes              NVARCHAR(500) NULL,
  source_id          INT           NOT NULL REFERENCES dbo.data_source(source_id),
  CONSTRAINT uq_election UNIQUE (election_type, constituency_no, year)
);

CREATE TABLE dbo.election_candidate (
  election_id    INT           NOT NULL REFERENCES dbo.election(election_id),
  position       INT           NOT NULL,
  candidate_name NVARCHAR(150) NOT NULL,
  party_code     VARCHAR(20)   NOT NULL REFERENCES dbo.party(code),
  votes          INT           NOT NULL,
  reported_pct   DECIMAL(5,2)  NULL,    -- vote share as published, when the source gives no valid-vote total
  is_winner      BIT           NOT NULL DEFAULT 0,
  PRIMARY KEY (election_id, position)
);

CREATE TABLE dbo.representative (
  representative_id INT IDENTITY(1,1) PRIMARY KEY,
  office            VARCHAR(3)    NOT NULL CHECK (office IN ('MLA','MP')),
  constituency_name NVARCHAR(100) NOT NULL,
  election_year     INT           NOT NULL,
  full_name         NVARCHAR(150) NOT NULL,
  party_code        VARCHAR(20)   NOT NULL REFERENCES dbo.party(code),
  is_current        BIT           NOT NULL DEFAULT 0,
  notes             NVARCHAR(300) NULL,
  source_id         INT           NOT NULL REFERENCES dbo.data_source(source_id)
);

/* Assembly segments of the Lok Sabha seat (Shirdi) */
CREATE TABLE dbo.pc_segment (
  pc_name      NVARCHAR(100) NOT NULL,
  ac_no        INT           NOT NULL,
  ac_name      NVARCHAR(100) NOT NULL,
  reservation  VARCHAR(10)   NULL,
  mla_name     NVARCHAR(150) NULL,
  party_code   VARCHAR(20)   NULL REFERENCES dbo.party(code),
  source_id    INT           NOT NULL REFERENCES dbo.data_source(source_id),
  PRIMARY KEY (pc_name, ac_no)
);

/* Census and profile figures */
CREATE TABLE dbo.constituency_fact (
  fact_key    VARCHAR(40)    NOT NULL PRIMARY KEY,
  label       NVARCHAR(120)  NOT NULL,
  area        NVARCHAR(80)   NOT NULL,     -- what the figure covers
  value_num   DECIMAL(14,2)  NULL,
  value_text  NVARCHAR(200)  NULL,
  unit        NVARCHAR(20)   NULL,
  as_of_year  INT            NULL,
  sort_order  INT            NOT NULL,
  source_id   INT            NOT NULL REFERENCES dbo.data_source(source_id)
);
GO

CREATE OR ALTER VIEW dbo.vw_election_result
AS
SELECT e.election_id, e.election_type, e.constituency_no, e.constituency_name, e.year,
       c.position, c.candidate_name, c.party_code, p.name_en AS party_name, c.votes, c.is_winner,
       CAST(COALESCE(CASE WHEN e.valid_votes > 0 THEN c.votes * 100.0 / e.valid_votes END, c.reported_pct) AS DECIMAL(5,2)) AS vote_pct
FROM dbo.election e
JOIN dbo.election_candidate c ON c.election_id = e.election_id
JOIN dbo.party p ON p.code = c.party_code;
GO

-- ================= Data (verified, see dbo.data_source) =================
INSERT INTO dbo.data_source (source_id, title, publisher, url, retrieved_on, notes) VALUES
  (1, N'Sangamner Assembly constituency', N'Wikipedia (results cite ECI / CEO Maharashtra)', N'https://en.wikipedia.org/wiki/Sangamner_Assembly_constituency', N'2026-12-16', N'Area: part of Rahata tehsil and the entire Sangamner tehsil (Delimitation Order 2008, p. 275).'),
  (2, N'Shirdi Lok Sabha constituency', N'Wikipedia (results cite ECI)', N'https://en.wikipedia.org/wiki/Shirdi_Lok_Sabha_constituency', N'2026-12-16', NULL),
  (3, N'Sangamner taluka', N'Wikipedia (Census of India 2011)', N'https://en.wikipedia.org/wiki/Sangamner_taluka', N'2026-12-16', NULL),
  (4, N'List of villages in Sangamner taluka', N'Wikipedia', N'https://en.wikipedia.org/wiki/List_of_villages_in_Sangamner_taluka', N'2026-12-16', N'Page says around 171 villages but lists 152 entries (3 duplicates). Spellings as published.'),
  (5, N'Sangamner', N'Wikipedia (Census of India 2011)', N'https://en.wikipedia.org/wiki/Sangamner', N'2026-12-16', NULL),
  (6, N'General Election to Assembly Constituencies, Nov 2024: Sangamner', N'Election Commission of India', N'https://results.eci.gov.in/ResultAcGenNov2024/candidateswise-S13217.htm', N'2026-12-16', N'Official 2024 result. Votes match source 1.');
INSERT INTO dbo.app_setting (setting_key, setting_value, description) VALUES
  (N'constituency_code', N'AC-217', N'Constituency this installation serves'),
  (N'default_language', N'MR', N'Default UI language'),
  (N'schema_version', N'2.0.0', N'Politex MVP schema, real data only');
INSERT INTO dbo.constituency (code, ac_number, name_en, name_hi, name_mr, district_en, district_mr, lok_sabha, state, reservation, mla_name, office_address, office_phone) VALUES
  (N'AC-217', 217, N'Sangamner', N'संगमनेर', N'संगमनेर', N'Ahilyanagar', N'अहिल्यानगर', N'Shirdi (SC)', N'Maharashtra', N'General', N'Amol Khatal-Patil', NULL, NULL);
INSERT INTO dbo.language (code, name_en, name_hi, name_mr, script, native_name) VALUES
  (N'MR', N'Marathi', N'मराठी', N'मराठी', N'Devanagari', N'मराठी'),
  (N'HI', N'Hindi', N'हिंदी', N'हिंदी', N'Devanagari', N'हिन्दी'),
  (N'EN', N'English', N'अंग्रेज़ी', N'इंग्रजी', N'Latin', N'English');
INSERT INTO dbo.geo_level (code, label, sort_order, is_ward) VALUES
  (N'constituency', N'Assembly constituency', 1, 0),
  (N'tehsil', N'Tehsil', 2, 0),
  (N'zp_group', N'ZP gat', 2, 0),
  (N'ps_gan', N'PS gan', 3, 0),
  (N'gp', N'Gram Panchayat', 4, 1),
  (N'village', N'Village', 5, 1),
  (N'ulb', N'Municipal Council', 2, 0),
  (N'prabhag', N'Prabhag', 3, 1),
  (N'booth', N'Polling booth', 6, 0);
INSERT INTO dbo.geo_level_child (parent_level, child_level) VALUES
  (N'constituency', N'tehsil'),
  (N'constituency', N'zp_group'),
  (N'constituency', N'ulb'),
  (N'tehsil', N'gp'),
  (N'tehsil', N'village'),
  (N'zp_group', N'ps_gan'),
  (N'ps_gan', N'gp'),
  (N'gp', N'village'),
  (N'village', N'booth'),
  (N'ulb', N'prabhag'),
  (N'prabhag', N'booth');
INSERT INTO dbo.geo_node (code, level_code, parent_code, name_en, name_hi, name_mr, ec_code, voter_count, source_id) VALUES
  (N'AC-217', N'constituency', NULL, N'217 – Sangamner Assembly Constituency', N'२१७ – संगमनेर विधानसभा मतदारसंघ', N'२१७ – संगमनेर विधानसभा मतदारसंघ', N'AC-217', 289934, 1),
  (N'TAL-SANGAMNER', N'tehsil', N'AC-217', N'Sangamner tehsil', N'संगमनेर तहसील', N'संगमनेर तालुका', NULL, NULL, 1),
  (N'TAL-RAHATA-PART', N'tehsil', N'AC-217', N'Rahata tehsil (part)', N'राहाता तहसील (भाग)', N'राहाता तालुका (भाग)', NULL, NULL, 1),
  (N'ULB-SANGAMNER', N'ulb', N'AC-217', N'Sangamner Municipal Council', N'संगमनेर नगर परिषद', N'संगमनेर नगरपरिषद', NULL, NULL, 5),
  (N'VIL-AKALAPUR', N'village', N'TAL-SANGAMNER', N'Akalapur', NULL, N'आकलापूर', NULL, NULL, 4),
  (N'VIL-AMBHORE', N'village', N'TAL-SANGAMNER', N'Ambhore', NULL, NULL, NULL, NULL, 4),
  (N'VIL-AMBIDUMALA', N'village', N'TAL-SANGAMNER', N'Ambidumala', NULL, NULL, NULL, NULL, 4),
  (N'VIL-AMBIKHALSA', N'village', N'TAL-SANGAMNER', N'Ambikhalsa', NULL, NULL, NULL, NULL, 4),
  (N'VIL-AMLEWADI', N'village', N'TAL-SANGAMNER', N'Amlewadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-ASHVI-BK', N'village', N'TAL-SANGAMNER', N'Ashvi Bk', NULL, N'आश्वी बुद्रुक', NULL, NULL, 4),
  (N'VIL-ASHVI-KD', N'village', N'TAL-SANGAMNER', N'Ashvi Kd', NULL, N'आश्वी खुर्द', NULL, NULL, 4),
  (N'VIL-AURANGPUR', N'village', N'TAL-SANGAMNER', N'Aurangpur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-BHOJDARI', N'village', N'TAL-SANGAMNER', N'Bhojdari', NULL, NULL, NULL, NULL, 4),
  (N'VIL-BIREWADI', N'village', N'TAL-SANGAMNER', N'Birewadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-BORBAN', N'village', N'TAL-SANGAMNER', N'Borban', NULL, NULL, NULL, NULL, 4),
  (N'VIL-BOTA', N'village', N'TAL-SANGAMNER', N'Bota', NULL, N'बोटा', NULL, NULL, 4),
  (N'VIL-CHANDANAPURI', N'village', N'TAL-SANGAMNER', N'Chandanapuri', NULL, N'चंदनापुरी', NULL, NULL, 4),
  (N'VIL-CHANEGOAN', N'village', N'TAL-SANGAMNER', N'Chanegoan', NULL, NULL, NULL, NULL, 4),
  (N'VIL-CHIKANI', N'village', N'TAL-SANGAMNER', N'Chikani', NULL, NULL, NULL, NULL, 4),
  (N'VIL-CHIKHALI', N'village', N'TAL-SANGAMNER', N'Chikhali', NULL, N'चिखली', NULL, NULL, 4),
  (N'VIL-CHINCHOLI-GURAV', N'village', N'TAL-SANGAMNER', N'Chincholi Gurav', NULL, NULL, NULL, NULL, 4),
  (N'VIL-CHINCHPUR-KD', N'village', N'TAL-SANGAMNER', N'Chinchpur Kd', NULL, NULL, NULL, NULL, 4),
  (N'VIL-DAREWADI', N'village', N'TAL-SANGAMNER', N'Darewadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-DAWAS', N'village', N'TAL-SANGAMNER', N'Dawas', NULL, NULL, NULL, NULL, 4),
  (N'VIL-DEVGOAN', N'village', N'TAL-SANGAMNER', N'Devgoan', NULL, NULL, NULL, NULL, 4),
  (N'VIL-DEVKAVTHE', N'village', N'TAL-SANGAMNER', N'Devkavthe', NULL, NULL, NULL, NULL, 4),
  (N'VIL-DHAD-KHURD', N'village', N'TAL-SANGAMNER', N'Dhad Khurd', NULL, NULL, NULL, NULL, 4),
  (N'VIL-DHANDARPHAL-BK', N'village', N'TAL-SANGAMNER', N'Dhandarphal Bk', NULL, N'धांदरफळ बुद्रुक', NULL, NULL, 4),
  (N'VIL-DHANDARPHAL-KD', N'village', N'TAL-SANGAMNER', N'Dhandarphal Kd', NULL, NULL, NULL, NULL, 4),
  (N'VIL-DIGRAS', N'village', N'TAL-SANGAMNER', N'Digras', NULL, NULL, NULL, NULL, 4),
  (N'VIL-DOLASANE', N'village', N'TAL-SANGAMNER', N'Dolasane', NULL, N'डोळासणे', NULL, NULL, 4),
  (N'VIL-DEVPUR', N'village', N'TAL-SANGAMNER', N'Devpur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-GHARGON', N'village', N'TAL-SANGAMNER', N'Ghargon', NULL, N'घारगाव', NULL, NULL, 4),
  (N'VIL-GHULEWADI', N'village', N'TAL-SANGAMNER', N'Ghulewadi', NULL, N'घुलेवाडी', NULL, NULL, 4),
  (N'VIL-GUNJALWADI', N'village', N'TAL-SANGAMNER', N'Gunjalwadi', NULL, N'गुंजाळवाडी', NULL, NULL, 4),
  (N'VIL-GANESHWADI', N'village', N'TAL-SANGAMNER', N'Ganeshwadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-JAKHORI', N'village', N'TAL-SANGAMNER', N'Jakhori', NULL, NULL, NULL, NULL, 4),
  (N'VIL-JAMBHUL-WADI', N'village', N'TAL-SANGAMNER', N'Jambhul Wadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-JAMBUT-BK', N'village', N'TAL-SANGAMNER', N'Jambut Bk', NULL, NULL, NULL, NULL, 4),
  (N'VIL-JAWALE-BALESHWAR', N'village', N'TAL-SANGAMNER', N'Jawale Baleshwar', NULL, NULL, NULL, NULL, 4),
  (N'VIL-JAWALE-KADLAG', N'village', N'TAL-SANGAMNER', N'Jawale Kadlag', NULL, NULL, NULL, NULL, 4),
  (N'VIL-JORVEE', N'village', N'TAL-SANGAMNER', N'Jorvee', NULL, N'जोर्वे', NULL, NULL, 4),
  (N'VIL-KANJAPUR', N'village', N'TAL-SANGAMNER', N'Kanjapur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KANKAPUR', N'village', N'TAL-SANGAMNER', N'Kankapur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KANOLI', N'village', N'TAL-SANGAMNER', N'Kanoli', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KARJULEPATHAR', N'village', N'TAL-SANGAMNER', N'Karjulepathar', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KARULE', N'village', N'TAL-SANGAMNER', N'Karule', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KASARADUMALA', N'village', N'TAL-SANGAMNER', N'Kasaradumala', NULL, N'कासारा दुमाला', NULL, NULL, 4),
  (N'VIL-KASARE', N'village', N'TAL-SANGAMNER', N'Kasare', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KHALI', N'village', N'TAL-SANGAMNER', N'Khali', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KHAMBE', N'village', N'TAL-SANGAMNER', N'Khambe', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KHANDARMALWADI', N'village', N'TAL-SANGAMNER', N'Khandarmalwadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KHANDGOAN', N'village', N'TAL-SANGAMNER', N'Khandgoan', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KHARADI', N'village', N'TAL-SANGAMNER', N'Kharadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KHARE', N'village', N'TAL-SANGAMNER', N'Khare', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KHARSHINDE', N'village', N'TAL-SANGAMNER', N'Kharshinde', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KOKANGOAN', N'village', N'TAL-SANGAMNER', N'Kokangoan', NULL, N'कोकणगाव', NULL, NULL, 4),
  (N'VIL-KOLHEWADI', N'village', N'TAL-SANGAMNER', N'Kolhewadi', NULL, N'कोल्हेवाडी', NULL, NULL, 4),
  (N'VIL-KOLWADE', N'village', N'TAL-SANGAMNER', N'Kolwade', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KONCHI', N'village', N'TAL-SANGAMNER', N'Konchi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KHED', N'village', N'TAL-SANGAMNER', N'Khed', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KOTHE-BK', N'village', N'TAL-SANGAMNER', N'Kothe Bk', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KAUTHE-DHANDARPHAL', N'village', N'TAL-SANGAMNER', N'Kauthe Dhandarphal', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KAUTHE-KAMLESHWAR', N'village', N'TAL-SANGAMNER', N'Kauthe Kamleshwar', NULL, N'कौठे कमळेश्वर', NULL, NULL, 4),
  (N'VIL-KOTHE-KD', N'village', N'TAL-SANGAMNER', N'Kothe Kd', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KOUTHE-MALKAPUR', N'village', N'TAL-SANGAMNER', N'Kouthe Malkapur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KURAN', N'village', N'TAL-SANGAMNER', N'Kuran', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KURKUNDI', N'village', N'TAL-SANGAMNER', N'Kurkundi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KURKUTWADI', N'village', N'TAL-SANGAMNER', N'Kurkutwadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-KAKADWADI', N'village', N'TAL-SANGAMNER', N'Kakadwadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-LOHARE', N'village', N'TAL-SANGAMNER', N'Lohare', NULL, NULL, NULL, NULL, 4),
  (N'VIL-MANCHI', N'village', N'TAL-SANGAMNER', N'Manchi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-MAHALWADI', N'village', N'TAL-SANGAMNER', N'Mahalwadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-MALDAD', N'village', N'TAL-SANGAMNER', N'Maldad', NULL, NULL, NULL, NULL, 4),
  (N'VIL-MALEGOAN-HAVELI', N'village', N'TAL-SANGAMNER', N'Malegoan Haveli', NULL, NULL, NULL, NULL, 4),
  (N'VIL-MALEGOAN-PATHAR', N'village', N'TAL-SANGAMNER', N'Malegoan Pathar', NULL, NULL, NULL, NULL, 4),
  (N'VIL-MALEWADI', N'village', N'TAL-SANGAMNER', N'Malewadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-MALUNJE', N'village', N'TAL-SANGAMNER', N'Malunje', NULL, N'मालुंजे', NULL, NULL, 4),
  (N'VIL-MANDVE-BK', N'village', N'TAL-SANGAMNER', N'Mandve Bk', NULL, N'मांडवे बुद्रुक', NULL, NULL, 4),
  (N'VIL-MANGLAPUR', N'village', N'TAL-SANGAMNER', N'Manglapur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-MANOLI', N'village', N'TAL-SANGAMNER', N'Manoli', NULL, NULL, NULL, NULL, 4),
  (N'VIL-MENDHAWAN', N'village', N'TAL-SANGAMNER', N'Mendhawan', NULL, NULL, NULL, NULL, 4),
  (N'VIL-MHASWANDI', N'village', N'TAL-SANGAMNER', N'Mhaswandi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-MIRPUR', N'village', N'TAL-SANGAMNER', N'Mirpur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-MIRZAPUR', N'village', N'TAL-SANGAMNER', N'Mirzapur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-NANDURI-DUMALA', N'village', N'TAL-SANGAMNER', N'Nanduri Dumala', NULL, NULL, NULL, NULL, 4),
  (N'VIL-NANDURKHANDRMAL', N'village', N'TAL-SANGAMNER', N'Nandurkhandrmal', NULL, NULL, NULL, NULL, 4),
  (N'VIL-NILWANDE', N'village', N'TAL-SANGAMNER', N'Nilwande', NULL, NULL, NULL, NULL, 4),
  (N'VIL-NIMAJ', N'village', N'TAL-SANGAMNER', N'Nimaj', NULL, NULL, NULL, NULL, 4),
  (N'VIL-NIMBALE', N'village', N'TAL-SANGAMNER', N'Nimbale', NULL, NULL, NULL, NULL, 4),
  (N'VIL-NIMGOAN-BHOJAPUR', N'village', N'TAL-SANGAMNER', N'Nimgoan Bhojapur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-NIMGOAN-BK', N'village', N'TAL-SANGAMNER', N'Nimgoan Bk', NULL, NULL, NULL, NULL, 4),
  (N'VIL-NIMGOAN-KD', N'village', N'TAL-SANGAMNER', N'Nimgoan Kd', NULL, NULL, NULL, NULL, 4),
  (N'VIL-NIMGAON-TEMBHI', N'village', N'TAL-SANGAMNER', N'Nimgaon Tembhi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-NIMGOANJALI', N'village', N'TAL-SANGAMNER', N'Nimgoanjali', NULL, N'निमगाव जाळी', NULL, NULL, 4),
  (N'VIL-NIMON', N'village', N'TAL-SANGAMNER', N'Nimon', NULL, N'निमोण', NULL, NULL, 4),
  (N'VIL-NANNAJ-DUMALA', N'village', N'TAL-SANGAMNER', N'Nannaj Dumala', NULL, NULL, NULL, NULL, 4),
  (N'VIL-OZER-BK', N'village', N'TAL-SANGAMNER', N'Ozer BK', NULL, NULL, NULL, NULL, 4),
  (N'VIL-OZER-KD', N'village', N'TAL-SANGAMNER', N'Ozer Kd', NULL, N'ओझर खुर्द', NULL, NULL, 4),
  (N'VIL-PALASKHEDE', N'village', N'TAL-SANGAMNER', N'Palaskhede', NULL, NULL, NULL, NULL, 4),
  (N'VIL-PANODI', N'village', N'TAL-SANGAMNER', N'Panodi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-PAREGAON-BK', N'village', N'TAL-SANGAMNER', N'Paregaon Bk', NULL, NULL, NULL, NULL, 4),
  (N'VIL-PAREGOAN-KD', N'village', N'TAL-SANGAMNER', N'Paregoan Kd', NULL, NULL, NULL, NULL, 4),
  (N'VIL-PEMGIRI', N'village', N'TAL-SANGAMNER', N'Pemgiri', NULL, N'पेमगिरी', NULL, NULL, 4),
  (N'VIL-PIMPALGAON-KONZIRA', N'village', N'TAL-SANGAMNER', N'Pimpalgaon konzira', NULL, NULL, NULL, NULL, 4),
  (N'VIL-PIMPALGAON-MATHA', N'village', N'TAL-SANGAMNER', N'Pimpalgaon Matha', NULL, NULL, NULL, NULL, 4),
  (N'VIL-PIMPALGOAN-DEPA', N'village', N'TAL-SANGAMNER', N'Pimpalgoan Depa', NULL, NULL, NULL, NULL, 4),
  (N'VIL-PIMPALGAON-KHAND', N'village', N'TAL-SANGAMNER', N'Pimpalgaon Khand', NULL, NULL, NULL, NULL, 4),
  (N'VIL-PIMPARNE', N'village', N'TAL-SANGAMNER', N'Pimparne', NULL, N'पिंपरणे', NULL, NULL, 4),
  (N'VIL-PIMPLE', N'village', N'TAL-SANGAMNER', N'Pimple', NULL, NULL, NULL, NULL, 4),
  (N'VIL-PIMPRI-LOUKI-AZAMPUR', N'village', N'TAL-SANGAMNER', N'Pimpri louki Azampur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-POKHARI-BALESHWAR', N'village', N'TAL-SANGAMNER', N'Pokhari Baleshwar', NULL, NULL, NULL, NULL, 4),
  (N'VIL-POKHARI-HAVELI', N'village', N'TAL-SANGAMNER', N'Pokhari Haveli', NULL, NULL, NULL, NULL, 4),
  (N'VIL-PRATAPPUR', N'village', N'TAL-SANGAMNER', N'Pratappur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-RAHIMPUR-MAL', N'village', N'TAL-SANGAMNER', N'Rahimpur(Mal)', NULL, NULL, NULL, NULL, 4),
  (N'VIL-RAHIMPUR-KHALE-GAON', N'village', N'TAL-SANGAMNER', N'Rahimpur(Khale Gaon)', NULL, NULL, NULL, NULL, 4),
  (N'VIL-RAJAPUR', N'village', N'TAL-SANGAMNER', N'Rajapur', NULL, N'राजापूर', NULL, NULL, 4),
  (N'VIL-RANKHAMBWADI', N'village', N'TAL-SANGAMNER', N'Rankhambwadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-RAYATE', N'village', N'TAL-SANGAMNER', N'Rayate', NULL, NULL, NULL, NULL, 4),
  (N'VIL-RAYATEWADI', N'village', N'TAL-SANGAMNER', N'Rayatewadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-SADATPUR', N'village', N'TAL-SANGAMNER', N'Sadatpur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-SAKUR', N'village', N'TAL-SANGAMNER', N'Sakur', NULL, N'साकुर', NULL, NULL, 4),
  (N'VIL-SAMNAPUR', N'village', N'TAL-SANGAMNER', N'Samnapur', NULL, N'समनापूर', NULL, NULL, 4),
  (N'VIL-SANGAMNER-KD', N'village', N'TAL-SANGAMNER', N'Sangamner Kd', NULL, N'संगमनेर खुर्द', NULL, NULL, 4),
  (N'VIL-SANGVI', N'village', N'TAL-SANGAMNER', N'Sangvi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-SAROLE-PATHAR', N'village', N'TAL-SANGAMNER', N'Sarole Pathar', NULL, N'सारोळे पठार', NULL, NULL, 4),
  (N'VIL-SAWARCHOL', N'village', N'TAL-SANGAMNER', N'Sawarchol', NULL, NULL, NULL, NULL, 4),
  (N'VIL-SAWARGOAN-GHULE', N'village', N'TAL-SANGAMNER', N'Sawargoan Ghule', NULL, NULL, NULL, NULL, 4),
  (N'VIL-SAWARGOAN-TAL', N'village', N'TAL-SANGAMNER', N'Sawargoan Tal', NULL, NULL, NULL, NULL, 4),
  (N'VIL-SAYKHINDI', N'village', N'TAL-SANGAMNER', N'Saykhindi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-SHEDGOAN', N'village', N'TAL-SANGAMNER', N'Shedgoan', NULL, NULL, NULL, NULL, 4),
  (N'VIL-SHIBLAPUR', N'village', N'TAL-SANGAMNER', N'Shiblapur', NULL, N'शिबलापूर', NULL, NULL, 4),
  (N'VIL-SHINDODI', N'village', N'TAL-SANGAMNER', N'Shindodi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-SHIRAPUR', N'village', N'TAL-SANGAMNER', N'Shirapur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-SHIRASGOAN-DHUPE', N'village', N'TAL-SANGAMNER', N'Shirasgoan Dhupe', NULL, NULL, NULL, NULL, 4),
  (N'VIL-SHINDEWADI', N'village', N'TAL-SANGAMNER', N'Shindewadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-SUKEWADI', N'village', N'TAL-SANGAMNER', N'Sukewadi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-TALEGOAN', N'village', N'TAL-SANGAMNER', N'Talegoan', NULL, NULL, NULL, NULL, 4),
  (N'VIL-TISGOAN', N'village', N'TAL-SANGAMNER', N'Tisgoan', NULL, NULL, NULL, NULL, 4),
  (N'VIL-TIGOAN', N'village', N'TAL-SANGAMNER', N'Tigoan', NULL, NULL, NULL, NULL, 4),
  (N'VIL-UMBRI-BALAPUR', N'village', N'TAL-SANGAMNER', N'Umbri Balapur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-VELHALE', N'village', N'TAL-SANGAMNER', N'Velhale', NULL, NULL, NULL, NULL, 4),
  (N'VIL-VADZARI', N'village', N'TAL-SANGAMNER', N'Vadzari', NULL, NULL, NULL, NULL, 4),
  (N'VIL-WADGOAN-LANDGA', N'village', N'TAL-SANGAMNER', N'Wadgoan Landga', NULL, NULL, NULL, NULL, 4),
  (N'VIL-WADGOANPAN', N'village', N'TAL-SANGAMNER', N'Wadgoanpan', NULL, N'वडगाव पान', NULL, NULL, 4),
  (N'VIL-WADZARI-BK', N'village', N'TAL-SANGAMNER', N'Wadzari Bk', NULL, NULL, NULL, NULL, 4),
  (N'VIL-WADZARI-KD', N'village', N'TAL-SANGAMNER', N'Wadzari Kd', NULL, NULL, NULL, NULL, 4),
  (N'VIL-WAGHAPUR', N'village', N'TAL-SANGAMNER', N'Waghapur', NULL, NULL, NULL, NULL, 4),
  (N'VIL-WANKUTE', N'village', N'TAL-SANGAMNER', N'Wankute', NULL, NULL, NULL, NULL, 4),
  (N'VIL-WARUDI-PATHAR', N'village', N'TAL-SANGAMNER', N'Warudi Pathar', NULL, NULL, NULL, NULL, 4),
  (N'VIL-WARVANDI', N'village', N'TAL-SANGAMNER', N'Warvandi', NULL, NULL, NULL, NULL, 4),
  (N'VIL-ZAREKATI', N'village', N'TAL-SANGAMNER', N'Zarekati', NULL, NULL, NULL, NULL, 4),
  (N'VIL-ZOLE', N'village', N'TAL-SANGAMNER', N'Zole', NULL, NULL, NULL, NULL, 4);
INSERT INTO dbo.geo_alias (geo_code, alias, lang_code) VALUES
  (N'ULB-SANGAMNER', N'Sangamner', N'EN'),
  (N'ULB-SANGAMNER', N'संगमनेर', N'MR'),
  (N'TAL-SANGAMNER', N'Sangamner taluka', N'EN'),
  (N'TAL-RAHATA-PART', N'Rahata', N'EN'),
  (N'TAL-RAHATA-PART', N'राहाता', N'MR'),
  (N'VIL-AKALAPUR', N'Akalapur', N'EN'),
  (N'VIL-AKALAPUR', N'आकलापूर', N'MR'),
  (N'VIL-AMBHORE', N'Ambhore', N'EN'),
  (N'VIL-AMBIDUMALA', N'Ambidumala', N'EN'),
  (N'VIL-AMBIKHALSA', N'Ambikhalsa', N'EN'),
  (N'VIL-AMLEWADI', N'Amlewadi', N'EN'),
  (N'VIL-ASHVI-BK', N'Ashvi Bk', N'EN'),
  (N'VIL-ASHVI-BK', N'आश्वी बुद्रुक', N'MR'),
  (N'VIL-ASHVI-BK', N'Ashvi Budruk', N'EN'),
  (N'VIL-ASHVI-KD', N'Ashvi Kd', N'EN'),
  (N'VIL-ASHVI-KD', N'आश्वी खुर्द', N'MR'),
  (N'VIL-ASHVI-KD', N'Ashvi Khurd', N'EN'),
  (N'VIL-AURANGPUR', N'Aurangpur', N'EN'),
  (N'VIL-BHOJDARI', N'Bhojdari', N'EN'),
  (N'VIL-BIREWADI', N'Birewadi', N'EN'),
  (N'VIL-BORBAN', N'Borban', N'EN'),
  (N'VIL-BOTA', N'Bota', N'EN'),
  (N'VIL-BOTA', N'बोटा', N'MR'),
  (N'VIL-CHANDANAPURI', N'Chandanapuri', N'EN'),
  (N'VIL-CHANDANAPURI', N'चंदनापुरी', N'MR'),
  (N'VIL-CHANEGOAN', N'Chanegoan', N'EN'),
  (N'VIL-CHIKANI', N'Chikani', N'EN'),
  (N'VIL-CHIKHALI', N'Chikhali', N'EN'),
  (N'VIL-CHIKHALI', N'चिखली', N'MR'),
  (N'VIL-CHINCHOLI-GURAV', N'Chincholi Gurav', N'EN'),
  (N'VIL-CHINCHPUR-KD', N'Chinchpur Kd', N'EN'),
  (N'VIL-DAREWADI', N'Darewadi', N'EN'),
  (N'VIL-DAWAS', N'Dawas', N'EN'),
  (N'VIL-DEVGOAN', N'Devgoan', N'EN'),
  (N'VIL-DEVKAVTHE', N'Devkavthe', N'EN'),
  (N'VIL-DHAD-KHURD', N'Dhad Khurd', N'EN'),
  (N'VIL-DHANDARPHAL-BK', N'Dhandarphal Bk', N'EN'),
  (N'VIL-DHANDARPHAL-BK', N'धांदरफळ बुद्रुक', N'MR'),
  (N'VIL-DHANDARPHAL-BK', N'Dhandarphal Budruk', N'EN'),
  (N'VIL-DHANDARPHAL-KD', N'Dhandarphal Kd', N'EN'),
  (N'VIL-DIGRAS', N'Digras', N'EN'),
  (N'VIL-DOLASANE', N'Dolasane', N'EN'),
  (N'VIL-DOLASANE', N'डोळासणे', N'MR'),
  (N'VIL-DEVPUR', N'Devpur', N'EN'),
  (N'VIL-GHARGON', N'Ghargon', N'EN'),
  (N'VIL-GHARGON', N'घारगाव', N'MR'),
  (N'VIL-GHARGON', N'Ghargaon', N'EN'),
  (N'VIL-GHULEWADI', N'Ghulewadi', N'EN'),
  (N'VIL-GHULEWADI', N'घुलेवाडी', N'MR'),
  (N'VIL-GUNJALWADI', N'Gunjalwadi', N'EN'),
  (N'VIL-GUNJALWADI', N'गुंजाळवाडी', N'MR'),
  (N'VIL-GANESHWADI', N'Ganeshwadi', N'EN'),
  (N'VIL-JAKHORI', N'Jakhori', N'EN'),
  (N'VIL-JAMBHUL-WADI', N'Jambhul Wadi', N'EN'),
  (N'VIL-JAMBUT-BK', N'Jambut Bk', N'EN'),
  (N'VIL-JAWALE-BALESHWAR', N'Jawale Baleshwar', N'EN'),
  (N'VIL-JAWALE-KADLAG', N'Jawale Kadlag', N'EN'),
  (N'VIL-JORVEE', N'Jorvee', N'EN'),
  (N'VIL-JORVEE', N'जोर्वे', N'MR'),
  (N'VIL-JORVEE', N'Jorve', N'EN'),
  (N'VIL-KANJAPUR', N'Kanjapur', N'EN'),
  (N'VIL-KANKAPUR', N'Kankapur', N'EN'),
  (N'VIL-KANOLI', N'Kanoli', N'EN'),
  (N'VIL-KARJULEPATHAR', N'Karjulepathar', N'EN'),
  (N'VIL-KARULE', N'Karule', N'EN'),
  (N'VIL-KASARADUMALA', N'Kasaradumala', N'EN'),
  (N'VIL-KASARADUMALA', N'कासारा दुमाला', N'MR'),
  (N'VIL-KASARADUMALA', N'Kasara Dumala', N'EN'),
  (N'VIL-KASARE', N'Kasare', N'EN'),
  (N'VIL-KHALI', N'Khali', N'EN'),
  (N'VIL-KHAMBE', N'Khambe', N'EN'),
  (N'VIL-KHANDARMALWADI', N'Khandarmalwadi', N'EN'),
  (N'VIL-KHANDGOAN', N'Khandgoan', N'EN'),
  (N'VIL-KHARADI', N'Kharadi', N'EN'),
  (N'VIL-KHARE', N'Khare', N'EN'),
  (N'VIL-KHARSHINDE', N'Kharshinde', N'EN'),
  (N'VIL-KOKANGOAN', N'Kokangoan', N'EN'),
  (N'VIL-KOKANGOAN', N'कोकणगाव', N'MR'),
  (N'VIL-KOKANGOAN', N'Kokangaon', N'EN'),
  (N'VIL-KOLHEWADI', N'Kolhewadi', N'EN'),
  (N'VIL-KOLHEWADI', N'कोल्हेवाडी', N'MR'),
  (N'VIL-KOLWADE', N'Kolwade', N'EN'),
  (N'VIL-KONCHI', N'Konchi', N'EN'),
  (N'VIL-KHED', N'Khed', N'EN'),
  (N'VIL-KOTHE-BK', N'Kothe Bk', N'EN'),
  (N'VIL-KAUTHE-DHANDARPHAL', N'Kauthe Dhandarphal', N'EN'),
  (N'VIL-KAUTHE-KAMLESHWAR', N'Kauthe Kamleshwar', N'EN'),
  (N'VIL-KAUTHE-KAMLESHWAR', N'कौठे कमळेश्वर', N'MR'),
  (N'VIL-KOTHE-KD', N'Kothe Kd', N'EN'),
  (N'VIL-KOUTHE-MALKAPUR', N'Kouthe Malkapur', N'EN'),
  (N'VIL-KURAN', N'Kuran', N'EN'),
  (N'VIL-KURKUNDI', N'Kurkundi', N'EN'),
  (N'VIL-KURKUTWADI', N'Kurkutwadi', N'EN'),
  (N'VIL-KAKADWADI', N'Kakadwadi', N'EN'),
  (N'VIL-LOHARE', N'Lohare', N'EN'),
  (N'VIL-MANCHI', N'Manchi', N'EN'),
  (N'VIL-MAHALWADI', N'Mahalwadi', N'EN'),
  (N'VIL-MALDAD', N'Maldad', N'EN'),
  (N'VIL-MALEGOAN-HAVELI', N'Malegoan Haveli', N'EN'),
  (N'VIL-MALEGOAN-PATHAR', N'Malegoan Pathar', N'EN'),
  (N'VIL-MALEWADI', N'Malewadi', N'EN'),
  (N'VIL-MALUNJE', N'Malunje', N'EN'),
  (N'VIL-MALUNJE', N'मालुंजे', N'MR'),
  (N'VIL-MANDVE-BK', N'Mandve Bk', N'EN'),
  (N'VIL-MANDVE-BK', N'मांडवे बुद्रुक', N'MR'),
  (N'VIL-MANDVE-BK', N'Mandve Budruk', N'EN'),
  (N'VIL-MANGLAPUR', N'Manglapur', N'EN'),
  (N'VIL-MANOLI', N'Manoli', N'EN'),
  (N'VIL-MENDHAWAN', N'Mendhawan', N'EN'),
  (N'VIL-MHASWANDI', N'Mhaswandi', N'EN'),
  (N'VIL-MIRPUR', N'Mirpur', N'EN'),
  (N'VIL-MIRZAPUR', N'Mirzapur', N'EN'),
  (N'VIL-NANDURI-DUMALA', N'Nanduri Dumala', N'EN'),
  (N'VIL-NANDURKHANDRMAL', N'Nandurkhandrmal', N'EN'),
  (N'VIL-NILWANDE', N'Nilwande', N'EN'),
  (N'VIL-NIMAJ', N'Nimaj', N'EN'),
  (N'VIL-NIMBALE', N'Nimbale', N'EN'),
  (N'VIL-NIMGOAN-BHOJAPUR', N'Nimgoan Bhojapur', N'EN'),
  (N'VIL-NIMGOAN-BK', N'Nimgoan Bk', N'EN'),
  (N'VIL-NIMGOAN-KD', N'Nimgoan Kd', N'EN'),
  (N'VIL-NIMGAON-TEMBHI', N'Nimgaon Tembhi', N'EN'),
  (N'VIL-NIMGOANJALI', N'Nimgoanjali', N'EN'),
  (N'VIL-NIMGOANJALI', N'निमगाव जाळी', N'MR'),
  (N'VIL-NIMGOANJALI', N'Nimgaon Jali', N'EN'),
  (N'VIL-NIMON', N'Nimon', N'EN'),
  (N'VIL-NIMON', N'निमोण', N'MR'),
  (N'VIL-NANNAJ-DUMALA', N'Nannaj Dumala', N'EN'),
  (N'VIL-OZER-BK', N'Ozer BK', N'EN'),
  (N'VIL-OZER-KD', N'Ozer Kd', N'EN'),
  (N'VIL-OZER-KD', N'ओझर खुर्द', N'MR'),
  (N'VIL-OZER-KD', N'Ojhar Khurd', N'EN'),
  (N'VIL-PALASKHEDE', N'Palaskhede', N'EN'),
  (N'VIL-PANODI', N'Panodi', N'EN'),
  (N'VIL-PAREGAON-BK', N'Paregaon Bk', N'EN'),
  (N'VIL-PAREGOAN-KD', N'Paregoan Kd', N'EN'),
  (N'VIL-PEMGIRI', N'Pemgiri', N'EN'),
  (N'VIL-PEMGIRI', N'पेमगिरी', N'MR'),
  (N'VIL-PIMPALGAON-KONZIRA', N'Pimpalgaon konzira', N'EN'),
  (N'VIL-PIMPALGAON-MATHA', N'Pimpalgaon Matha', N'EN'),
  (N'VIL-PIMPALGOAN-DEPA', N'Pimpalgoan Depa', N'EN'),
  (N'VIL-PIMPALGAON-KHAND', N'Pimpalgaon Khand', N'EN'),
  (N'VIL-PIMPARNE', N'Pimparne', N'EN'),
  (N'VIL-PIMPARNE', N'पिंपरणे', N'MR'),
  (N'VIL-PIMPLE', N'Pimple', N'EN'),
  (N'VIL-PIMPRI-LOUKI-AZAMPUR', N'Pimpri louki Azampur', N'EN'),
  (N'VIL-POKHARI-BALESHWAR', N'Pokhari Baleshwar', N'EN'),
  (N'VIL-POKHARI-HAVELI', N'Pokhari Haveli', N'EN'),
  (N'VIL-PRATAPPUR', N'Pratappur', N'EN'),
  (N'VIL-RAHIMPUR-MAL', N'Rahimpur(Mal)', N'EN'),
  (N'VIL-RAHIMPUR-KHALE-GAON', N'Rahimpur(Khale Gaon)', N'EN'),
  (N'VIL-RAJAPUR', N'Rajapur', N'EN'),
  (N'VIL-RAJAPUR', N'राजापूर', N'MR'),
  (N'VIL-RANKHAMBWADI', N'Rankhambwadi', N'EN'),
  (N'VIL-RAYATE', N'Rayate', N'EN'),
  (N'VIL-RAYATEWADI', N'Rayatewadi', N'EN'),
  (N'VIL-SADATPUR', N'Sadatpur', N'EN'),
  (N'VIL-SAKUR', N'Sakur', N'EN'),
  (N'VIL-SAKUR', N'साकुर', N'MR'),
  (N'VIL-SAMNAPUR', N'Samnapur', N'EN'),
  (N'VIL-SAMNAPUR', N'समनापूर', N'MR'),
  (N'VIL-SANGAMNER-KD', N'Sangamner Kd', N'EN'),
  (N'VIL-SANGAMNER-KD', N'संगमनेर खुर्द', N'MR'),
  (N'VIL-SANGAMNER-KD', N'Sangamner Khurd', N'EN'),
  (N'VIL-SANGVI', N'Sangvi', N'EN'),
  (N'VIL-SAROLE-PATHAR', N'Sarole Pathar', N'EN'),
  (N'VIL-SAROLE-PATHAR', N'सारोळे पठार', N'MR'),
  (N'VIL-SAWARCHOL', N'Sawarchol', N'EN'),
  (N'VIL-SAWARGOAN-GHULE', N'Sawargoan Ghule', N'EN'),
  (N'VIL-SAWARGOAN-TAL', N'Sawargoan Tal', N'EN'),
  (N'VIL-SAYKHINDI', N'Saykhindi', N'EN'),
  (N'VIL-SHEDGOAN', N'Shedgoan', N'EN'),
  (N'VIL-SHIBLAPUR', N'Shiblapur', N'EN'),
  (N'VIL-SHIBLAPUR', N'शिबलापूर', N'MR'),
  (N'VIL-SHIBLAPUR', N'Shibalapur', N'EN'),
  (N'VIL-SHINDODI', N'Shindodi', N'EN'),
  (N'VIL-SHIRAPUR', N'Shirapur', N'EN'),
  (N'VIL-SHIRASGOAN-DHUPE', N'Shirasgoan Dhupe', N'EN'),
  (N'VIL-SHINDEWADI', N'Shindewadi', N'EN'),
  (N'VIL-SUKEWADI', N'Sukewadi', N'EN'),
  (N'VIL-TALEGOAN', N'Talegoan', N'EN'),
  (N'VIL-TISGOAN', N'Tisgoan', N'EN'),
  (N'VIL-TIGOAN', N'Tigoan', N'EN'),
  (N'VIL-UMBRI-BALAPUR', N'Umbri Balapur', N'EN'),
  (N'VIL-VELHALE', N'Velhale', N'EN'),
  (N'VIL-VADZARI', N'Vadzari', N'EN'),
  (N'VIL-WADGOAN-LANDGA', N'Wadgoan Landga', N'EN'),
  (N'VIL-WADGOANPAN', N'Wadgoanpan', N'EN'),
  (N'VIL-WADGOANPAN', N'वडगाव पान', N'MR'),
  (N'VIL-WADGOANPAN', N'Wadgaon Pan', N'EN'),
  (N'VIL-WADZARI-BK', N'Wadzari Bk', N'EN'),
  (N'VIL-WADZARI-KD', N'Wadzari Kd', N'EN'),
  (N'VIL-WAGHAPUR', N'Waghapur', N'EN'),
  (N'VIL-WANKUTE', N'Wankute', N'EN'),
  (N'VIL-WARUDI-PATHAR', N'Warudi Pathar', N'EN'),
  (N'VIL-WARVANDI', N'Warvandi', N'EN'),
  (N'VIL-ZAREKATI', N'Zarekati', N'EN'),
  (N'VIL-ZOLE', N'Zole', N'EN'),
  (N'VIL-WADGOANPAN', N'Wadgavpan', N'EN');
INSERT INTO dbo.department (code, name_en, name_mr, name_hi, head_designation) VALUES
  (N'DEP-TAHSIL', N'Tahsil Office, Sangamner', N'तहसील कार्यालय, संगमनेर', N'तहसील कार्यालय, संगमनेर', N'Tahsildar'),
  (N'DEP-PS', N'Panchayat Samiti, Sangamner', N'पंचायत समिती, संगमनेर', N'पंचायत समिति, संगमनेर', N'Block Development Officer'),
  (N'DEP-NP', N'Sangamner Municipal Council', N'संगमनेर नगरपरिषद', N'संगमनेर नगर परिषद', N'Chief Officer'),
  (N'DEP-MSEDCL', N'MSEDCL (Mahavitaran), Sangamner', N'महावितरण, संगमनेर', N'महावितरण, संगमनेर', N'Executive Engineer'),
  (N'DEP-PWD', N'Public Works Department, Sangamner', N'सार्वजनिक बांधकाम विभाग, संगमनेर', N'लोक निर्माण विभाग, संगमनेर', N'Deputy Engineer'),
  (N'DEP-ZP-WATER', N'ZP Rural Water Supply, Sangamner', N'जि.प. ग्रामीण पाणीपुरवठा, संगमनेर', N'जि.प. ग्रामीण जल आपूर्ति, संगमनेर', N'Deputy Engineer'),
  (N'DEP-HEALTH', N'Sub-District Hospital, Sangamner', N'उपजिल्हा रुग्णालय, संगमनेर', N'उप-जिला अस्पताल, संगमनेर', N'Medical Superintendent'),
  (N'DEP-IRRIGATION', N'Water Resources Department (Pravara canals)', N'जलसंपदा विभाग (प्रवरा कालवे)', N'जल संसाधन विभाग (प्रवरा नहरें)', N'Executive Engineer'),
  (N'DEP-AGRI', N'Taluka Agriculture Office, Sangamner', N'तालुका कृषी अधिकारी कार्यालय, संगमनेर', N'तालुका कृषि अधिकारी कार्यालय, संगमनेर', N'Taluka Agriculture Officer'),
  (N'DEP-SUPPLY', N'Supply (Ration) Branch, Tahsil Office', N'पुरवठा शाखा, तहसील कार्यालय', N'आपूर्ति (राशन) शाखा, तहसील कार्यालय', N'Supply Inspector'),
  (N'DEP-WCD', N'Child Development Project Office (ICDS), Sangamner', N'एकात्मिक बाल विकास प्रकल्प कार्यालय, संगमनेर', N'एकीकृत बाल विकास परियोजना कार्यालय, संगमनेर', N'Child Development Project Officer'),
  (N'DEP-POLICE', N'Sangamner Police', N'संगमनेर पोलीस', N'संगमनेर पुलिस', N'Sub-Divisional Police Officer');
INSERT INTO dbo.priority (code, name_en, name_hi, name_mr, level, sla_hours) VALUES
  (N'CRITICAL', N'Critical', N'अति आवश्यक', N'अतितातडीचे', 1, 24),
  (N'HIGH', N'High', N'उच्च', N'उच्च', 2, 48),
  (N'MEDIUM', N'Medium', N'मध्यम', N'मध्यम', 3, 72),
  (N'LOW', N'Low', N'कम', N'कमी', 4, 120);
INSERT INTO dbo.complaint_category (code, name_en, name_hi, name_mr, default_department, default_priority, keywords) VALUES
  (N'CAT-WATER', N'Drinking water / tanker', N'पेयजल / टैंकर', N'पिण्याचे पाणी / टँकर', N'DEP-ZP-WATER', N'CRITICAL', N'water,tanker,पाणी,टँकर,पानी'),
  (N'CAT-PIPELINE', N'Pipeline leakage', N'पाइपलाइन रिसाव', N'जलवाहिनी गळती', N'DEP-ZP-WATER', N'MEDIUM', N'pipeline,leak,गळती,जलवाहिनी'),
  (N'CAT-JJM', N'Jal Jeevan Mission work pending', N'जल जीवन मिशन काम अधूरा', N'जल जीवन मिशन काम अपूर्ण', N'DEP-ZP-WATER', N'MEDIUM', N'jal jeevan,JJM,नळ,जल जीवन'),
  (N'CAT-SATBARA', N'7/12 extract correction', N'7/12 उतारा सुधार', N'सातबारा उतारा दुरुस्ती', N'DEP-TAHSIL', N'MEDIUM', N'7/12,satbara,सातबारा,उतारा'),
  (N'CAT-FERFAR', N'Mutation (ferfar) pending', N'नामांतरण (फेरफार) लंबित', N'फेरफार नोंद प्रलंबित', N'DEP-TAHSIL', N'MEDIUM', N'ferfar,mutation,फेरफार,वारस'),
  (N'CAT-CERTIFICATE', N'Income / caste certificate', N'आय / जाति प्रमाणपत्र', N'उत्पन्न / जात दाखला', N'DEP-TAHSIL', N'HIGH', N'certificate,दाखला,प्रमाणपत्र'),
  (N'CAT-ROAD', N'Village road repair', N'गांव सड़क मरम्मत', N'गाव रस्ता दुरुस्ती', N'DEP-PWD', N'MEDIUM', N'road,रस्ता,सड़क,खड्डे'),
  (N'CAT-CULVERT', N'Bridge / culvert damaged', N'पुल / पुलिया क्षतिग्रस्त', N'पूल / मोरी नादुरुस्त', N'DEP-PWD', N'HIGH', N'bridge,culvert,पूल,मोरी'),
  (N'CAT-TRANSFORMER', N'Transformer (DP) failed', N'ट्रांसफार्मर खराब', N'रोहित्र (डीपी) नादुरुस्त', N'DEP-MSEDCL', N'CRITICAL', N'transformer,DP,रोहित्र,डीपी'),
  (N'CAT-AGRI-PUMP', N'Farm pump supply hours', N'कृषि पंप बिजली आपूर्ति', N'शेतीपंप वीजपुरवठा', N'DEP-MSEDCL', N'HIGH', N'pump,वीज,शेतीपंप,बिजली'),
  (N'CAT-LADKI-BAHIN', N'Ladki Bahin instalment', N'लाडकी बहिण किस्त', N'लाडकी बहीण हप्ता', N'DEP-WCD', N'HIGH', N'ladki bahin,लाडकी बहीण,हप्ता'),
  (N'CAT-RATION', N'Ration card', N'राशन कार्ड', N'शिधापत्रिका', N'DEP-SUPPLY', N'MEDIUM', N'ration,शिधापत्रिका,रेशन,राशन'),
  (N'CAT-CROP-INSURANCE', N'Crop insurance claim', N'फसल बीमा दावा', N'पीक विमा दावा', N'DEP-AGRI', N'HIGH', N'crop insurance,पीक विमा,फसल बीमा'),
  (N'CAT-CANAL', N'Canal water rotation', N'नहर पानी रोटेशन', N'कालवा पाणी आवर्तन', N'DEP-IRRIGATION', N'HIGH', N'canal,आवर्तन,कालवा,नहर'),
  (N'CAT-HEALTH', N'Hospital / health service', N'अस्पताल / स्वास्थ्य सेवा', N'रुग्णालय / आरोग्य सेवा', N'DEP-HEALTH', N'HIGH', N'hospital,रुग्णालय,आरोग्य,अस्पताल'),
  (N'CAT-OTHER', N'Other', N'अन्य', N'इतर', N'DEP-PS', N'LOW', NULL);
INSERT INTO dbo.complaint_status (code, name_en, name_hi, name_mr, sort_order, is_open, is_final) VALUES
  (N'NEW', N'New', N'नया', N'नवीन', 1, 1, 0),
  (N'FORWARDED', N'Forwarded to department', N'विभाग को भेजा', N'विभागाकडे पाठवले', 2, 1, 0),
  (N'FOLLOW_UP', N'Follow-up with officer', N'अधिकारी से अनुवर्ती', N'अधिकाऱ्यांकडे पाठपुरावा', 3, 1, 0),
  (N'RESOLVED', N'Resolved', N'हल किया गया', N'निराकरण झाले', 4, 0, 0),
  (N'CLOSED', N'Closed – citizen informed', N'बंद – नागरिक को सूचित', N'बंद – नागरिकास कळवले', 5, 0, 1),
  (N'OUT_OF_SCOPE', N'Outside jurisdiction', N'क्षेत्राधिकार से बाहर', N'कार्यक्षेत्राबाहेर', 6, 0, 1);
INSERT INTO dbo.complaint_status_transition (from_status, to_status) VALUES
  (N'NEW', N'FORWARDED'),
  (N'NEW', N'OUT_OF_SCOPE'),
  (N'NEW', N'RESOLVED'),
  (N'FORWARDED', N'FOLLOW_UP'),
  (N'FORWARDED', N'RESOLVED'),
  (N'FORWARDED', N'OUT_OF_SCOPE'),
  (N'FOLLOW_UP', N'FOLLOW_UP'),
  (N'FOLLOW_UP', N'RESOLVED'),
  (N'FOLLOW_UP', N'OUT_OF_SCOPE'),
  (N'RESOLVED', N'CLOSED'),
  (N'RESOLVED', N'FOLLOW_UP');
INSERT INTO dbo.source_channel (code, name_en, name_mr) VALUES
  (N'WALK_IN', N'Walk-in at office', N'कार्यालयात प्रत्यक्ष'),
  (N'PHONE', N'Phone call', N'फोन'),
  (N'WHATSAPP', N'WhatsApp', N'व्हॉट्सॲप'),
  (N'JANATA_DARBAR', N'Janata Darbar', N'जनता दरबार'),
  (N'LETTER', N'Letter / application', N'पत्र / अर्ज'),
  (N'EMAIL', N'Email', N'ईमेल'),
  (N'IMPORT', N'Imported register', N'आयात नोंदवही');
INSERT INTO dbo.permission (code, description) VALUES
  (N'masters.manage', N'Create and edit master data'),
  (N'grievances.view', N'View complaints'),
  (N'grievances.assign', N'Register, assign and forward complaints'),
  (N'grievances.close', N'Resolve and close complaints'),
  (N'cadre.manage', N'Manage party cadre'),
  (N'reports.view', N'View dashboards and reports'),
  (N'pii.reveal', N'See citizen phone numbers and addresses');
INSERT INTO dbo.role (code, name_en) VALUES
  (N'MLA', N'MLA'),
  (N'PA', N'Personal assistant'),
  (N'OFFICE_HEAD', N'Office coordinator'),
  (N'OPERATOR', N'Data entry operator'),
  (N'FIELD', N'Field coordinator'),
  (N'VIEWER', N'Viewer');
INSERT INTO dbo.role_permission (role_code, permission_code) VALUES
  (N'MLA', N'masters.manage'),
  (N'MLA', N'grievances.view'),
  (N'MLA', N'grievances.assign'),
  (N'MLA', N'grievances.close'),
  (N'MLA', N'cadre.manage'),
  (N'MLA', N'reports.view'),
  (N'MLA', N'pii.reveal'),
  (N'PA', N'masters.manage'),
  (N'PA', N'grievances.view'),
  (N'PA', N'grievances.assign'),
  (N'PA', N'grievances.close'),
  (N'PA', N'cadre.manage'),
  (N'PA', N'reports.view'),
  (N'PA', N'pii.reveal'),
  (N'OFFICE_HEAD', N'grievances.view'),
  (N'OFFICE_HEAD', N'grievances.assign'),
  (N'OFFICE_HEAD', N'grievances.close'),
  (N'OFFICE_HEAD', N'reports.view'),
  (N'OFFICE_HEAD', N'pii.reveal'),
  (N'OPERATOR', N'grievances.view'),
  (N'OPERATOR', N'grievances.assign'),
  (N'FIELD', N'grievances.view'),
  (N'FIELD', N'cadre.manage'),
  (N'VIEWER', N'grievances.view'),
  (N'VIEWER', N'reports.view');
INSERT INTO dbo.text_cleaning_rule (sort_order, rule_type, find_text, replace_with, description) VALUES
  (10, N'REPLACE', N'॥', N'।', N'Double danda to single danda'),
  (20, N'REPLACE', N'..', N'.', N'Repeated full stops'),
  (30, N'REPLACE', N' ,', N',', N'Space before comma'),
  (40, N'SPELLING', N'संगमणेर', N'संगमनेर', N'Common misspelling of Sangamner'),
  (60, N'SPELLING', N'शिधा पत्रिका', N'शिधापत्रिका', N'Ration card written as two words'),
  (70, N'SPELLING', N'ग्राम पंचायत', N'ग्रामपंचायत', N'Gram Panchayat written as two words');
INSERT INTO dbo.alert_rule (code, name_en, rule_type, window_days, threshold_pct, min_count, stale_days, severity) VALUES
  (N'RISING_WARD_7D', N'Complaints in a ward and category up 50% week on week', N'RISING_COUNT', 7, 50, 4, NULL, N'critical'),
  (N'RISING_WARD_30D', N'Complaints in a ward and category up 40% month on month', N'RISING_COUNT', 30, 40, 6, NULL, N'warning'),
  (N'SLA_BREACH', N'Open complaint past its SLA due date', N'SLA_BREACH', NULL, NULL, NULL, NULL, N'warning'),
  (N'STALE_7D', N'Open complaint with no update for 7 days', N'STALE_STATUS', NULL, NULL, NULL, 7, N'info');
INSERT INTO dbo.party (code, name_en, name_mr, is_alliance_member_note) VALUES
  (N'SHS', N'Shiv Sena', N'शिवसेना', N'Shiv Sena (Eknath Shinde), 2022–present'),
  (N'SS', N'Shiv Sena (before 2022 split)', N'शिवसेना', NULL),
  (N'SS(UBT)', N'Shiv Sena (Uddhav Balasaheb Thackeray)', N'शिवसेना (उद्धव बाळासाहेब ठाकरे)', NULL),
  (N'INC', N'Indian National Congress', N'भारतीय राष्ट्रीय काँग्रेस', NULL),
  (N'INC(I)', N'Indian National Congress (Indira)', NULL, NULL),
  (N'IC(S)', N'Indian Congress (Socialist)', NULL, NULL),
  (N'BJP', N'Bharatiya Janata Party', N'भारतीय जनता पक्ष', NULL),
  (N'NCP', N'Nationalist Congress Party', N'राष्ट्रवादी काँग्रेस पक्ष', NULL),
  (N'VBA', N'Vanchit Bahujan Aghadi', N'वंचित बहुजन आघाडी', NULL),
  (N'MNS', N'Maharashtra Navnirman Sena', N'महाराष्ट्र नवनिर्माण सेना', NULL),
  (N'BSP', N'Bahujan Samaj Party', N'बहुजन समाज पक्ष', NULL),
  (N'CPI', N'Communist Party of India', N'भारतीय कम्युनिस्ट पक्ष', NULL),
  (N'JD', N'Janata Dal', NULL, NULL),
  (N'JP', N'Janata Party', NULL, NULL),
  (N'ABJS', N'Akhil Bharatiya Jana Sangh', NULL, NULL),
  (N'SSP', N'Samyukta Socialist Party', NULL, NULL),
  (N'PSP', N'Praja Socialist Party', NULL, NULL),
  (N'SJP', N'Samajwadi Jan Parishad', NULL, NULL),
  (N'DP', N'Doordarshi Party', NULL, NULL),
  (N'IND', N'Independent', N'अपक्ष', NULL),
  (N'NOTA', N'None of the Above', N'वरीलपैकी कोणीही नाही', NULL);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 2024, 289934, 220581, 219111, 76.08, 10560, 1, N'Only the leading candidates are itemised in the source; 1,360 valid votes went to other candidates.', 6);
DECLARE @eAC2024 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC2024, 1, N'Amol Khatal-Patil', N'SHS', 112386, NULL, 1),
  (@eAC2024, 2, N'Balasaheb Thorat', N'INC', 101826, NULL, 0),
  (@eAC2024, 3, N'Abdulaziz Ahmedsharif Vohara', N'VBA', 2069, NULL, 0),
  (@eAC2024, 4, N'None of the Above', N'NOTA', 1470, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 2019, 270499, 194902, 193041, 72.05, 62252, 1, NULL, 1);
DECLARE @eAC2019 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC2019, 1, N'Balasaheb (Vijay Bhausaheb) Thorat', N'INC', 125380, NULL, 1),
  (@eAC2019, 2, N'Sahebrao Ramchandra Navale', N'SS', 63128, NULL, 0),
  (@eAC2019, 3, N'Bapusaheb Bhagvat Tajane', N'VBA', 1897, NULL, 0),
  (@eAC2019, 4, N'None of the Above', N'NOTA', 1692, NULL, 0),
  (@eAC2019, 5, N'Sharad Dnyandev Gorde', N'MNS', 1182, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 2014, 253927, 182232, 180803, 71.77, 58805, 1, NULL, 1);
DECLARE @eAC2014 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC2014, 1, N'Balasaheb (Vijay Bhausaheb) Thorat', N'INC', 103564, NULL, 1),
  (@eAC2014, 2, N'Janardan Mhatarba Aher', N'SS', 44759, NULL, 0),
  (@eAC2014, 3, N'Rajesh Madhav Chaudhari', N'BJP', 25007, NULL, 0),
  (@eAC2014, 4, N'Abasaheb Sambhajirao Thorat', N'NCP', 2650, NULL, 0),
  (@eAC2014, 5, N'Adv. Prakash Kachru Aher', N'BSP', 1394, NULL, 0),
  (@eAC2014, 6, N'None of the Above', N'NOTA', 1273, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 2009, 229249, 153267, 153134, 66.86, 55376, 1, NULL, 1);
DECLARE @eAC2009 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC2009, 1, N'Balasaheb (Vijay Bhausaheb) Thorat', N'INC', 96686, NULL, 1),
  (@eAC2009, 2, N'Babasaheb Dhondiba Kute', N'SS', 41310, NULL, 0),
  (@eAC2009, 3, N'Adv. Nishatai Shiurkar', N'SJP', 4227, NULL, 0),
  (@eAC2009, 4, N'Bapu Paraji Randhir', N'IND', 2772, NULL, 0),
  (@eAC2009, 5, N'Dr. Bhanudas Genuji Dere', N'IND', 2575, NULL, 0),
  (@eAC2009, 6, N'Ramdas Laxman Suralkar', N'IND', 1443, NULL, 0),
  (@eAC2009, 7, N'Suman Subhash Pande', N'IND', 1280, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 2004, 232771, 169033, 168995, 72.62, 75757, 1, NULL, 1);
DECLARE @eAC2004 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC2004, 1, N'Balasaheb (Vijay Bhausaheb) Thorat', N'INC', 120058, NULL, 1),
  (@eAC2004, 2, N'Sambhajirao Ramchandra Thorat', N'SS', 44301, NULL, 0),
  (@eAC2004, 3, N'Suryabhan Baburao Gore', N'BSP', 4636, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 1999, 194656, 144639, 136738, 74.3, 21451, 1, NULL, 1);
DECLARE @eAC1999 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC1999, 1, N'Balasaheb (Vijay Bhausaheb) Thorat', N'INC', 61975, NULL, 1),
  (@eAC1999, 2, N'Bapusaheb Namdeo Gulve', N'SS', 40524, NULL, 0),
  (@eAC1999, 3, N'Krishnarao (Dilip) Sayaram Shinde', N'NCP', 30799, NULL, 0),
  (@eAC1999, 4, N'Shivnath Sakharam Jadhav', N'CPI', 2589, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 1995, 188292, 148142, 144423, 78.68, 14654, 1, NULL, 1);
DECLARE @eAC1995 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC1995, 1, N'Balasaheb (Vijay Bhausaheb) Thorat', N'INC', 73611, NULL, 1),
  (@eAC1995, 2, N'Bapusaheb Namdeo Gulve', N'IND', 58957, NULL, 0),
  (@eAC1995, 3, N'Sahebrao Ramchandra Navale', N'JD', 6779, NULL, 0),
  (@eAC1995, 4, N'Arun Damu Ithape', N'SS', 1949, NULL, 0),
  (@eAC1995, 5, N'Ramesh Lahuji Gaikwad', N'IND', 876, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 1990, 168434, 117455, 115697, 69.73, 4862, 1, NULL, 1);
DECLARE @eAC1990 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC1990, 1, N'Balasaheb (Vijay Bhausaheb) Thorat', N'INC', 57465, NULL, 1),
  (@eAC1990, 2, N'Vasantrao Sakharam Gunjal', N'BJP', 52603, NULL, 0),
  (@eAC1990, 3, N'Dashrath Namdeo Sawant', N'JD', 1713, NULL, 0),
  (@eAC1990, 4, N'Asha Bapusaheb Bhangare', N'IND', 1328, NULL, 0),
  (@eAC1990, 5, N'Kisan Bhadu Patil', N'DP', 838, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 1985, 129034, 92314, 90573, 71.54, 10159, 1, NULL, 1);
DECLARE @eAC1985 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC1985, 1, N'Balasaheb (Vijay Bhausaheb) Thorat', N'IND', 40218, NULL, 1),
  (@eAC1985, 2, N'Shakuntala Khanderao Thorat', N'INC', 30059, NULL, 0),
  (@eAC1985, 3, N'Gangadhar Bajaba Andhale', N'IC(S)', 15208, NULL, 0),
  (@eAC1985, 4, N'Trimbakrao Gangadhar Sonawane', N'CPI', 3135, NULL, 0),
  (@eAC1985, 5, N'Kisan Vithoba Varpe', N'IND', 955, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 1980, 117986, 75105, 73730, 63.66, 2040, 1, NULL, 1);
DECLARE @eAC1980 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC1980, 1, N'B. J. Khatal-Patil', N'INC(I)', 37885, NULL, 1),
  (@eAC1980, 2, N'Sambhaji Ramchandra Thorat', N'IND', 35845, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 1978, 105445, 79449, 76981, 75.35, 1101, 1, NULL, 1);
DECLARE @eAC1978 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC1978, 1, N'Balasaheb (Vijay Bhausaheb) Thorat', N'INC', 33627, NULL, 1),
  (@eAC1978, 2, N'B. J. Khatal-Patil', N'JP', 32526, NULL, 0),
  (@eAC1978, 3, N'Trimbakrao Gangadhar Sonawane', N'CPI', 5805, NULL, 0),
  (@eAC1978, 4, N'Hyder Mohommed Patel', N'IND', 1940, NULL, 0),
  (@eAC1978, 5, N'Tukaram Jijaba Gunjan', N'IND', 1545, NULL, 0),
  (@eAC1978, 6, N'Haribhau Kisan Gadekar', N'IND', 1061, NULL, 0),
  (@eAC1978, 7, N'Dadasaheb Baban Wale', N'IND', 477, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 1972, 105721, 64051, 61724, 60.58, 36974, 1, NULL, 1);
DECLARE @eAC1972 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC1972, 1, N'B. J. Khatal-Patil', N'INC', 47634, NULL, 1),
  (@eAC1972, 2, N'Mohanrao Abasaheb Gade', N'IND', 10660, NULL, 0),
  (@eAC1972, 3, N'Laxmikant Deshpande', N'ABJS', 2991, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 1967, 89294, 63120, 59303, 70.69, 1398, 1, NULL, 1);
DECLARE @eAC1967 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC1967, 1, N'B. J. Khatal-Patil', N'INC', 28919, NULL, 1),
  (@eAC1967, 2, N'B. G. Durve', N'SSP', 27521, NULL, 0),
  (@eAC1967, 3, N'S. N. Jaju', N'ABJS', 2863, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 1962, 71604, 45536, 42319, 63.59, 947, 1, NULL, 1);
DECLARE @eAC1962 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC1962, 1, N'B. J. Khatal-Patil', N'INC', 16854, NULL, 1),
  (@eAC1962, 2, N'Datta Appaji Deshmukh', N'IND', 15907, NULL, 0),
  (@eAC1962, 3, N'Bhaskar Govindrao Durve', N'PSP', 9558, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'AC', 217, N'Sangamner', N'GEN', 1957, 121875, 106428, 106428, 87.33, 486, 2, N'Bombay State. Two-member seat (one reserved for ST); two winners.', 1);
DECLARE @eAC1957 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@eAC1957, 1, N'Narayan Ramji Navali (ST)', N'IND', 30219, NULL, 1),
  (@eAC1957, 2, N'Datta Appaji Deshmukh', N'IND', 29733, NULL, 1),
  (@eAC1957, 3, N'Rambhan Sakharam Nagare', N'IND', 13472, NULL, 0),
  (@eAC1957, 4, N'Sagaji Narayan Deshmukh (ST)', N'INC', 11667, NULL, 0),
  (@eAC1957, 5, N'Gopala Dhondu Bhangare (ST)', N'IND', 10517, NULL, 0),
  (@eAC1957, 6, N'Shivrao Bhavanrao Thorat', N'INC', 8836, NULL, 0),
  (@eAC1957, 7, N'Pandurang Dhavalaji Sabale (ST)', N'IND', 1984, NULL, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'PC', NULL, N'Shirdi', N'SC', 2024, 1677335, 1060418, NULL, 63.12, 50529, 1, N'Electors from the source infobox. Valid votes not given; vote share shown by the source.', 2);
DECLARE @ePC2024 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@ePC2024, 1, N'Bhausaheb Rajaram Wakchaure', N'SS(UBT)', 476900, 45.0, 1),
  (@ePC2024, 2, N'Sadashiv Lokhande', N'SHS', 426371, 40.23, 0),
  (@ePC2024, 3, N'Utkarsha Rupwate', N'VBA', 90929, 8.58, 0),
  (@ePC2024, 4, N'Bhausaheb Ramnath Wakchaure', N'IND', 14006, 1.32, 0),
  (@ePC2024, 5, N'Ramchandra Namdev Jadhav', N'BSP', 7040, 0.66, 0),
  (@ePC2024, 6, N'Ravindra Kallayya Swamy', N'IND', 5537, 0.52, 0),
  (@ePC2024, 7, N'None of the Above', N'NOTA', 5380, 0.51, 0);
INSERT INTO dbo.election (election_type, constituency_no, constituency_name, reservation, year, registered_electors, votes_polled, valid_votes, turnout_pct, margin, seats, notes, source_id) VALUES
  (N'PC', NULL, N'Shirdi', N'SC', 2019, NULL, 1030502, NULL, 64.93, 120195, 1, N'Electors and NOTA not given in the source.', 2);
DECLARE @ePC2019 INT = SCOPE_IDENTITY();
INSERT INTO dbo.election_candidate (election_id, position, candidate_name, party_code, votes, reported_pct, is_winner) VALUES
  (@ePC2019, 1, N'Sadashiv Lokhande', N'SS', 486820, 47.29, 1),
  (@ePC2019, 2, N'Bhausaheb Malhari Kamble', N'INC', 366625, 35.62, 0),
  (@ePC2019, 3, N'Sanjay Laxman Sukhdan', N'VBA', 63287, 6.15, 0),
  (@ePC2019, 4, N'Adv. Bansi Satpute', N'CPI', 20300, 1.97, 0),
  (@ePC2019, 5, N'Pradip Sunil Sarode', N'IND', 12946, 1.26, 0);
INSERT INTO dbo.representative (office, constituency_name, election_year, full_name, party_code, is_current, notes, source_id) VALUES
  (N'MLA', N'Sangamner', 1957, N'Datta Appaji Deshmukh', N'IND', 0, NULL, 1),
  (N'MLA', N'Sangamner', 1957, N'Narayan Ramji Navali (ST)', N'IND', 0, NULL, 1),
  (N'MLA', N'Sangamner', 1962, N'B. J. Khatal-Patil', N'INC', 0, NULL, 1),
  (N'MLA', N'Sangamner', 1967, N'B. J. Khatal-Patil', N'INC', 0, NULL, 1),
  (N'MLA', N'Sangamner', 1972, N'B. J. Khatal-Patil', N'INC', 0, NULL, 1),
  (N'MLA', N'Sangamner', 1978, N'Balasaheb Thorat', N'INC', 0, NULL, 1),
  (N'MLA', N'Sangamner', 1980, N'B. J. Khatal-Patil', N'INC(I)', 0, NULL, 1),
  (N'MLA', N'Sangamner', 1985, N'Balasaheb Thorat', N'IND', 0, NULL, 1),
  (N'MLA', N'Sangamner', 1990, N'Balasaheb Thorat', N'INC', 0, NULL, 1),
  (N'MLA', N'Sangamner', 1995, N'Balasaheb Thorat', N'INC', 0, NULL, 1),
  (N'MLA', N'Sangamner', 1999, N'Balasaheb Thorat', N'INC', 0, NULL, 1),
  (N'MLA', N'Sangamner', 2004, N'Balasaheb Thorat', N'INC', 0, NULL, 1),
  (N'MLA', N'Sangamner', 2009, N'Balasaheb Thorat', N'INC', 0, NULL, 1),
  (N'MLA', N'Sangamner', 2014, N'Balasaheb Thorat', N'INC', 0, NULL, 1),
  (N'MLA', N'Sangamner', 2019, N'Balasaheb Thorat', N'INC', 0, NULL, 1),
  (N'MLA', N'Sangamner', 2024, N'Amol Khatal-Patil', N'SHS', 1, NULL, 1),
  (N'MP', N'Shirdi', 2009, N'Bhausaheb Wakchaure', N'SS', 0, NULL, 2),
  (N'MP', N'Shirdi', 2014, N'Sadashiv Lokhande', N'SS', 0, NULL, 2),
  (N'MP', N'Shirdi', 2019, N'Sadashiv Lokhande', N'SS', 0, NULL, 2),
  (N'MP', N'Shirdi', 2024, N'Bhausaheb Rajaram Wakchaure', N'SS(UBT)', 1, N'Elected on the SS(UBT) ticket. The source infobox notes a June 2026 report of a move to the Shinde Shiv Sena; not verified here.', 2);
INSERT INTO dbo.pc_segment (pc_name, ac_no, ac_name, reservation, mla_name, party_code, source_id) VALUES
  (N'Shirdi', 216, N'Akole', N'ST', N'Kiran Lahamate', N'NCP', 2),
  (N'Shirdi', 217, N'Sangamner', NULL, N'Amol Khatal', N'SHS', 2),
  (N'Shirdi', 218, N'Shirdi', NULL, N'Radhakrishna Vikhe Patil', N'BJP', 2),
  (N'Shirdi', 219, N'Kopargaon', NULL, N'Ashutosh Kale', N'NCP', 2),
  (N'Shirdi', 220, N'Shrirampur', N'SC', N'Hemant Ogle', N'INC', 2),
  (N'Shirdi', 221, N'Nevasa', NULL, N'Vitthal Langhe', N'SHS', 2);
INSERT INTO dbo.constituency_fact (fact_key, label, area, value_num, value_text, unit, as_of_year, sort_order, source_id) VALUES
  (N'ac_electors_2024', N'Registered electors', N'217 Sangamner AC', 289934, NULL, NULL, 2024, 1, 6),
  (N'ac_turnout_2024', N'Turnout, Assembly 2024', N'217 Sangamner AC', 76.08, NULL, N'%', 2024, 2, 1),
  (N'pc_electors_2024', N'Registered electors', N'Shirdi Lok Sabha (SC)', 1677335, NULL, NULL, 2024, 3, 2),
  (N'taluka_population', N'Population', N'Sangamner taluka', 487939, NULL, NULL, 2011, 10, 3),
  (N'taluka_area', N'Area', N'Sangamner taluka', 1705.06, NULL, N'km²', 2011, 11, 3),
  (N'taluka_urban', N'Urban population', N'Sangamner taluka', 17.97, NULL, N'%', 2011, 12, 3),
  (N'taluka_sex_ratio', N'Sex ratio (females per 1,000 males)', N'Sangamner taluka', 943, NULL, NULL, 2011, 13, 3),
  (N'taluka_sc', N'Scheduled Castes', N'Sangamner taluka', 8.36, NULL, N'%', 2011, 14, 3),
  (N'taluka_st', N'Scheduled Tribes', N'Sangamner taluka', 10.59, NULL, N'%', 2011, 15, 3),
  (N'taluka_marathi', N'Marathi speakers', N'Sangamner taluka', 90.1, NULL, N'%', 2011, 16, 3),
  (N'taluka_villages', N'Villages', N'Sangamner taluka', 171, NULL, NULL, NULL, 17, 4),
  (N'city_population', N'Population', N'Sangamner Municipal Council', 65804, NULL, NULL, 2011, 20, 5),
  (N'ac_area', N'Area covered', N'217 Sangamner AC', NULL, N'Entire Sangamner tehsil and part of Rahata tehsil', NULL, 2008, 30, 1);
GO
-- ===== 002_grievance_tracking.sql =====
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

-- ===== 003_auth.sql =====
/* =====================================================================
   003 – Sign-in, sessions, access control and audit
   Password lockout, server-side sessions (only token hashes are stored),
   an area limit for field staff, the users.manage permission and a
   System administrator role, and more audit actions. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 003_auth.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

-- Sign-in state on each user. password_hash already exists (scrypt, set by the backend).
IF COL_LENGTH('dbo.app_user', 'failed_logins') IS NULL
  ALTER TABLE dbo.app_user ADD
    failed_logins        INT          NOT NULL CONSTRAINT df_app_user_failed DEFAULT 0,
    locked_until         DATETIME2(0) NULL,
    must_change_password BIT          NOT NULL CONSTRAINT df_app_user_mustchange DEFAULT 1,
    password_changed_at  DATETIME2(0) NULL,
    -- Field staff see only complaints inside this place (and the places under it). NULL = whole constituency.
    geo_scope            VARCHAR(40)  NULL CONSTRAINT fk_app_user_geo_scope REFERENCES dbo.geo_node(code);
GO

-- Server-side sessions. The browser holds a random token; only its SHA-256 is stored here.
IF OBJECT_ID('dbo.auth_session') IS NULL
CREATE TABLE dbo.auth_session (
  session_id   BIGINT IDENTITY(1,1) PRIMARY KEY,
  token_hash   CHAR(64)      NOT NULL CONSTRAINT uq_auth_session_token UNIQUE,
  user_code    VARCHAR(20)   NOT NULL REFERENCES dbo.app_user(code),
  created_at   DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME(),
  last_seen_at DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME(),
  expires_at   DATETIME2(0)  NOT NULL,
  revoked_at   DATETIME2(0)  NULL,
  ip_address   VARCHAR(45)   NULL,
  user_agent   NVARCHAR(300) NULL
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_auth_session_user')
  CREATE INDEX ix_auth_session_user ON dbo.auth_session(user_code, revoked_at);
GO

-- Audit: sign-ins, number reveals and password changes too (action names up to 20 characters)
DECLARE @ck SYSNAME = (SELECT name FROM sys.check_constraints
                       WHERE parent_object_id = OBJECT_ID('dbo.audit_log') AND definition LIKE '%action%');
IF @ck IS NOT NULL AND (@ck <> 'ck_audit_log_action' OR COL_LENGTH('dbo.audit_log', 'action') < 20)
  EXEC ('ALTER TABLE dbo.audit_log DROP CONSTRAINT ' + @ck);
IF COL_LENGTH('dbo.audit_log', 'action') < 20
  ALTER TABLE dbo.audit_log ALTER COLUMN action VARCHAR(20) NOT NULL;
IF OBJECT_ID('dbo.ck_audit_log_action') IS NULL
  ALTER TABLE dbo.audit_log ADD CONSTRAINT ck_audit_log_action CHECK (action IN
    ('INSERT', 'UPDATE', 'DELETE', 'IMPORT', 'LOGIN', 'LOGIN_FAILED', 'LOGOUT', 'REVEAL',
     'PASSWORD_CHANGE', 'PASSWORD_RESET', 'DENIED'));
GO
IF COL_LENGTH('dbo.audit_log', 'ip_address') IS NULL
  ALTER TABLE dbo.audit_log ADD ip_address VARCHAR(45) NULL;
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_audit_log_record')
  CREATE INDEX ix_audit_log_record ON dbo.audit_log(table_name, record_key, created_at);
GO

-- Managing staff accounts is its own permission, and a System administrator role holds everything
IF NOT EXISTS (SELECT 1 FROM dbo.permission WHERE code = 'users.manage')
  INSERT INTO dbo.permission (code, description) VALUES ('users.manage', N'Create staff accounts, set roles and reset passwords');
IF NOT EXISTS (SELECT 1 FROM dbo.role WHERE code = 'ADMIN')
  INSERT INTO dbo.role (code, name_en) VALUES ('ADMIN', N'System administrator');
INSERT INTO dbo.role_permission (role_code, permission_code)
SELECT r.code, p.code
FROM dbo.role r CROSS JOIN dbo.permission p
WHERE r.code IN ('ADMIN', 'MLA', 'PA')
  AND NOT EXISTS (SELECT 1 FROM dbo.role_permission x WHERE x.role_code = r.code AND x.permission_code = p.code);
GO

/* A place and every place under it: used to limit field staff to their area */
CREATE OR ALTER FUNCTION dbo.fn_geo_descendants (@code VARCHAR(40))
RETURNS TABLE
AS
RETURN
  WITH down AS (
    SELECT g.code FROM dbo.geo_node g WHERE g.code = @code
    UNION ALL
    SELECT c.code FROM dbo.geo_node c JOIN down d ON c.parent_code = d.code
  )
  SELECT code FROM down;
GO

UPDATE dbo.app_setting SET setting_value = '2.2.0' WHERE setting_key = 'schema_version';
GO


-- ===== 004_alerts_and_language.sql =====
/* =====================================================================
   004 – Alert rules that close themselves, keywords in English letters
   usp_run_alert_rules now also closes an alert when its reason is gone:
   a ward and category no longer rising, a due date moved later, a
   complaint updated after "no follow-up" was raised. Before this, an
   open rising alert silenced that ward and category for good.
   Category keywords gain Marathi typed in English letters (pani, rasta,
   vij …) so imported text like "gavat pani nahi" finds its category.
   Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 004_alerts_and_language.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

/* Raises alerts, and closes the ones whose reason is gone. Run every hour from the backend scheduler or a
   SQL Agent job. @as_of lets you replay the rules for a past date (tests, sample data). */
CREATE OR ALTER PROCEDURE dbo.usp_run_alert_rules
  @as_of DATETIME2(0) = NULL
AS
BEGIN
  SET NOCOUNT ON;
  SET @as_of = COALESCE(@as_of, SYSUTCDATETIME());

  -- 1. Rising complaint counts per ward and category
  DECLARE @rule VARCHAR(40), @days INT, @pct INT, @min INT, @sev VARCHAR(10);
  -- tempdb may use another collation than this database
  CREATE TABLE #rising (ward_code VARCHAR(40) COLLATE DATABASE_DEFAULT NOT NULL,
                        category_code VARCHAR(32) COLLATE DATABASE_DEFAULT NOT NULL,
                        cur INT NOT NULL, prev INT NOT NULL);
  DECLARE rules CURSOR LOCAL FAST_FORWARD FOR
    SELECT code, window_days, threshold_pct, min_count, severity
    FROM dbo.alert_rule WHERE active = 1 AND rule_type = 'RISING_COUNT';
  OPEN rules;
  FETCH NEXT FROM rules INTO @rule, @days, @pct, @min, @sev;
  WHILE @@FETCH_STATUS = 0
  BEGIN
    TRUNCATE TABLE #rising;
    INSERT INTO #rising (ward_code, category_code, cur, prev)
    SELECT ward_code, category_code, cur, prev
    FROM (
      SELECT w.ward_code, c.category_code,
             SUM(CASE WHEN c.received_at >  DATEADD(DAY, -@days, @as_of) THEN 1 ELSE 0 END) AS cur,
             SUM(CASE WHEN c.received_at <= DATEADD(DAY, -@days, @as_of) THEN 1 ELSE 0 END) AS prev
      FROM dbo.complaint c
      CROSS APPLY dbo.fn_geo_ward(c.geo_code) w
      WHERE c.received_at >  DATEADD(DAY, -2 * @days, @as_of)
        AND c.received_at <= @as_of
      GROUP BY w.ward_code, c.category_code
    ) k
    WHERE k.cur >= @min
      AND k.cur * 100 >= k.prev * (100 + @pct);

    INSERT INTO dbo.alert (rule_code, severity, title, detail, geo_code, category_code, metric_value, baseline_value, raised_at)
    SELECT @rule, @sev,
           LEFT(N'Rising complaints: ' + cat.name_en + N' – ' + g.name_en, 200),
           CONCAT(k.cur, N' complaints in the last ', @days, N' days vs ', k.prev,
                  N' in the ', @days, N' days before'),
           k.ward_code, k.category_code, k.cur, k.prev, @as_of
    FROM #rising k
    JOIN dbo.geo_node g ON g.code = k.ward_code
    JOIN dbo.complaint_category cat ON cat.code = k.category_code
    WHERE NOT EXISTS (SELECT 1 FROM dbo.alert a
                      WHERE a.rule_code = @rule AND a.geo_code = k.ward_code
                        AND a.category_code = k.category_code AND a.resolved_at IS NULL);

    -- No longer rising: close it, so the next rise raises a new alert
    UPDATE a SET resolved_at = @as_of
    FROM dbo.alert a
    WHERE a.rule_code = @rule AND a.resolved_at IS NULL AND a.raised_at <= @as_of
      AND NOT EXISTS (SELECT 1 FROM #rising k WHERE k.ward_code = a.geo_code AND k.category_code = a.category_code);

    FETCH NEXT FROM rules INTO @rule, @days, @pct, @min, @sev;
  END;
  CLOSE rules; DEALLOCATE rules;
  DROP TABLE #rising;

  -- 2. SLA breached (open complaint past due date). A complaint reopened, or due again after its date moved,
  --    gets a new alert once the earlier one is closed.
  INSERT INTO dbo.alert (rule_code, severity, title, detail, geo_code, category_code, complaint_id, metric_value, raised_at)
  SELECT r.code, r.severity,
         LEFT(N'Overdue: ' + c.ticket_no + N' – ' + cat.name_en, 200),
         CONCAT(N'Due ', FORMAT(c.due_at, 'dd MMM yyyy HH:mm'), N', ',
                DATEDIFF(HOUR, c.due_at, @as_of), N' h overdue with ', d.name_en),
         c.geo_code, c.category_code, c.complaint_id, DATEDIFF(HOUR, c.due_at, @as_of), @as_of
  FROM dbo.alert_rule r
  JOIN dbo.complaint c ON c.due_at < @as_of AND c.received_at <= @as_of
  JOIN dbo.complaint_status s ON s.code = c.status_code AND s.is_open = 1
  JOIN dbo.complaint_category cat ON cat.code = c.category_code
  JOIN dbo.department d ON d.code = c.department_code
  WHERE r.active = 1 AND r.rule_type = 'SLA_BREACH'
    AND NOT EXISTS (SELECT 1 FROM dbo.alert a WHERE a.rule_code = r.code AND a.complaint_id = c.complaint_id
                    AND a.resolved_at IS NULL);

  -- Due date moved later (priority changed): no longer overdue
  UPDATE a SET resolved_at = @as_of
  FROM dbo.alert a
  JOIN dbo.alert_rule r ON r.code = a.rule_code AND r.rule_type = 'SLA_BREACH'
  JOIN dbo.complaint c ON c.complaint_id = a.complaint_id
  WHERE a.resolved_at IS NULL AND (c.due_at IS NULL OR c.due_at >= @as_of);

  -- 3. Stale: open complaint with no event for N days
  INSERT INTO dbo.alert (rule_code, severity, title, detail, geo_code, category_code, complaint_id, metric_value, raised_at)
  SELECT r.code, r.severity,
         LEFT(N'No follow-up: ' + c.ticket_no + N' – ' + cat.name_en, 200),
         CONCAT(N'No update for ', DATEDIFF(DAY, ev.last_at, @as_of), N' days (status: ', s.name_en, N')'),
         c.geo_code, c.category_code, c.complaint_id, DATEDIFF(DAY, ev.last_at, @as_of), @as_of
  FROM dbo.alert_rule r
  JOIN dbo.complaint c ON c.received_at <= @as_of
  JOIN dbo.complaint_status s ON s.code = c.status_code AND s.is_open = 1
  JOIN dbo.complaint_category cat ON cat.code = c.category_code
  CROSS APPLY (SELECT MAX(e.created_at) AS last_at FROM dbo.complaint_event e
               WHERE e.complaint_id = c.complaint_id AND e.created_at <= @as_of) ev
  WHERE r.active = 1 AND r.rule_type = 'STALE_STATUS'
    AND ev.last_at < DATEADD(DAY, -r.stale_days, @as_of)
    AND NOT EXISTS (SELECT 1 FROM dbo.alert a WHERE a.rule_code = r.code AND a.complaint_id = c.complaint_id
                    AND a.resolved_at IS NULL);

  -- Someone followed up (a note, call or status change after the alert): close it
  UPDATE a SET resolved_at = @as_of
  FROM dbo.alert a
  JOIN dbo.alert_rule r ON r.code = a.rule_code AND r.rule_type = 'STALE_STATUS'
  WHERE a.resolved_at IS NULL
    AND EXISTS (SELECT 1 FROM dbo.complaint_event e
                WHERE e.complaint_id = a.complaint_id AND e.created_at > a.raised_at AND e.created_at <= @as_of);

  -- Close alerts whose complaint is no longer open
  UPDATE a SET resolved_at = @as_of
  FROM dbo.alert a
  JOIN dbo.complaint c ON c.complaint_id = a.complaint_id
  JOIN dbo.complaint_status s ON s.code = c.status_code AND s.is_open = 0
  WHERE a.resolved_at IS NULL;
END;
GO

-- Marathi typed in English letters, for suggesting a category from imported text. Words already there are skipped.
DECLARE @kw TABLE (code VARCHAR(32), word NVARCHAR(60));
INSERT INTO @kw (code, word) VALUES
  ('CAT-AGRI-PUMP', N'vij'), ('CAT-AGRI-PUMP', N'veej'), ('CAT-AGRI-PUMP', N'shetipump'), ('CAT-AGRI-PUMP', N'motor'),
  ('CAT-CANAL', N'kalva'), ('CAT-CANAL', N'kalwa'), ('CAT-CANAL', N'avartan'), ('CAT-CANAL', N'aavartan'),
  ('CAT-CERTIFICATE', N'dakhla'), ('CAT-CERTIFICATE', N'dakhala'), ('CAT-CERTIFICATE', N'pramanpatra'),
  ('CAT-CROP-INSURANCE', N'pik vima'), ('CAT-CROP-INSURANCE', N'peek vima'), ('CAT-CROP-INSURANCE', N'pikvima'),
  ('CAT-CULVERT', N'pul'), ('CAT-CULVERT', N'mori'),
  ('CAT-FERFAR', N'ferphar'), ('CAT-FERFAR', N'varas'),
  ('CAT-HEALTH', N'davakhana'), ('CAT-HEALTH', N'dawakhana'), ('CAT-HEALTH', N'rugnalay'), ('CAT-HEALTH', N'arogya'),
  ('CAT-JJM', N'nal yojana'), ('CAT-JJM', N'jal jivan'),
  ('CAT-LADKI-BAHIN', N'ladki bahin'), ('CAT-LADKI-BAHIN', N'hapta'),
  ('CAT-PIPELINE', N'galti'), ('CAT-PIPELINE', N'galati'), ('CAT-PIPELINE', N'jalvahini'),
  ('CAT-RATION', N'reshan'), ('CAT-RATION', N'rashan'), ('CAT-RATION', N'shidhapatrika'),
  ('CAT-ROAD', N'rasta'), ('CAT-ROAD', N'raste'), ('CAT-ROAD', N'rastya'), ('CAT-ROAD', N'khadde'), ('CAT-ROAD', N'sadak'),
  ('CAT-SATBARA', N'utara'), ('CAT-SATBARA', N'saatbara'),
  ('CAT-TRANSFORMER', N'rohitra'), ('CAT-TRANSFORMER', N'dipi'),
  ('CAT-WATER', N'pani'), ('CAT-WATER', N'paani'), ('CAT-WATER', N'tankar');

UPDATE c SET keywords = LEFT(CONCAT(c.keywords, CASE WHEN c.keywords > N'' THEN N',' END, n.words), 500)
FROM dbo.complaint_category c
JOIN (SELECT k.code, STRING_AGG(k.word, N',') AS words
      FROM @kw k JOIN dbo.complaint_category cc ON cc.code = k.code
      WHERE NOT EXISTS (SELECT 1 FROM STRING_SPLIT(COALESCE(cc.keywords, N''), N',') s
                        WHERE LTRIM(RTRIM(s.value)) = k.word)
      GROUP BY k.code) n ON n.code = c.code;
GO

UPDATE dbo.app_setting SET setting_value = '2.3.0' WHERE setting_key = 'schema_version';
GO

-- ===== 005_alert_rule_settings.sql =====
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

-- ===== 006_privacy.sql =====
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

-- ===== 007_village_coordinates.sql =====
/* =====================================================================
   007 – Village coordinates (ward map)
   Points for the villages that OpenStreetMap or Wikidata name the same way
   inside Sangamner taluka (exact name or a near-identical spelling; two
   places on one point were left out). 16 of 150: the rest are entered under
   Masters → Geography (latitude / longitude) or come with the boundary
   files (tracker G01). Only empty coordinates are filled. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 007_village_coordinates.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

MERGE dbo.data_source AS t
USING (VALUES
  (7, N'OpenStreetMap: village points (Nominatim search)', N'OpenStreetMap contributors (ODbL)',
   N'https://www.openstreetmap.org/copyright', '2026-12-18', N'Latitude / longitude of 13 villages and Sangamner town'),
  (8, N'Wikidata: village coordinates (P625)', N'Wikidata (CC0)', N'https://www.wikidata.org/',
   '2026-12-18', N'Latitude / longitude of 3 villages')
) AS s (source_id, title, publisher, url, retrieved_on, notes)
ON t.source_id = s.source_id
WHEN NOT MATCHED THEN INSERT (source_id, title, publisher, url, retrieved_on, notes)
  VALUES (s.source_id, s.title, s.publisher, s.url, s.retrieved_on, s.notes);
GO

UPDATE g SET latitude = v.lat, longitude = v.lon, updated_at = SYSUTCDATETIME()
FROM dbo.geo_node g
JOIN (VALUES
  ('VIL-AKALAPUR', 19.278253, 74.204082),  -- Akalapur · https://www.openstreetmap.org/node/3224654544
  ('VIL-BOTA', 19.257005, 74.144101),  -- Bota · https://www.openstreetmap.org/node/2213151068
  ('VIL-GHARGON', 19.322733, 74.171309),  -- Ghargaon · https://www.openstreetmap.org/node/2213151069
  ('VIL-GHULEWADI', 19.601555, 74.193456),  -- Ghulewadi · https://www.openstreetmap.org/node/3189624674
  ('VIL-JORVEE', 19.542869, 74.278026),  -- Jorve · https://www.openstreetmap.org/node/3224627662
  ('VIL-KAKADWADI', 19.7116, 74.2792),  -- Kakadwadi · https://www.wikidata.org/wiki/Q107222674
  ('VIL-KANOLI', 19.5291, 74.295),  -- Kanoli · https://www.wikidata.org/wiki/Q107439593
  ('VIL-KHARSHINDE', 19.4628, 74.4233),  -- Kharshinde · https://www.wikidata.org/wiki/Q107222819
  ('VIL-LOHARE', 19.636482, 74.388645),  -- Lohare · https://www.openstreetmap.org/node/3224627663
  ('VIL-MANDVE-BK', 19.337094, 73.912536),  -- Mandwe · https://www.openstreetmap.org/node/13717771186
  ('VIL-NIMON', 19.711021, 74.193516),  -- Nimon · https://www.openstreetmap.org/node/3019801146
  ('VIL-PIMPARNE', 19.517662, 74.278319),  -- Pimparne · https://www.openstreetmap.org/node/14210702512
  ('VIL-SHIBLAPUR', 19.494027, 74.361137),  -- Shibalapur · https://www.openstreetmap.org/node/14210650273
  ('VIL-WAGHAPUR', 19.413928, 74.027173),  -- Waghapur · https://www.openstreetmap.org/node/3224796671
  ('VIL-WANKUTE', 19.294249, 74.452236),  -- Wankute · https://www.openstreetmap.org/node/3188252627
  ('VIL-WARVANDI', 19.421937, 74.378816)   -- Varvandi · https://www.openstreetmap.org/node/2980704610
) AS v (code, lat, lon) ON v.code = g.code
WHERE g.latitude IS NULL AND g.longitude IS NULL;
GO

UPDATE dbo.app_setting SET setting_value = '2.6.0' WHERE setting_key = 'schema_version';
GO

-- ===== 008_cadre_designations.sql =====
/* =====================================================================
   008 – Cadre designations as data
   The list of karyakarta roles (booth pramukh, village pramukh …) moves from
   the web app's code into the database, next to the other reference lists
   the app now reads from GET /api/reference. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 008_cadre_designations.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('dbo.cadre_designation') IS NULL
  CREATE TABLE dbo.cadre_designation (
    name_en    NVARCHAR(60)  NOT NULL PRIMARY KEY,   -- stored as text on dbo.cadre.designation
    name_mr    NVARCHAR(60)  NULL,
    sort_order INT           NOT NULL,
    active     BIT           NOT NULL DEFAULT 1
  );
GO

MERGE dbo.cadre_designation AS t
USING (VALUES
  (N'ZP gat pramukh',  N'जि.प. गट प्रमुख', 10),
  (N'PS gan pramukh',  N'पं.स. गण प्रमुख', 20),
  (N'Village pramukh', N'गाव प्रमुख',      30),
  (N'Prabhag pramukh', N'प्रभाग प्रमुख',   40),
  (N'Booth pramukh',   N'बूथ प्रमुख',      50),
  (N'Volunteer',       N'कार्यकर्ता',       60)
) AS s (name_en, name_mr, sort_order)
ON t.name_en = s.name_en
WHEN NOT MATCHED THEN INSERT (name_en, name_mr, sort_order) VALUES (s.name_en, s.name_mr, s.sort_order);
GO

UPDATE dbo.app_setting SET setting_value = '2.7.0' WHERE setting_key = 'schema_version';
GO
