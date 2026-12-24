/* =====================================================================
   012 – Events and invitations, notifications
   - dbo.event: functions the MLA is invited to or attends (weddings,
     inaugurations, party meetings…), with date and time for the calendar.
     The person who gave the invitation is kept like a Work done person:
     mobile encrypted by the API, hash for duplicates, last 4 for display,
     contact_consent NULL not asked / 1 agreed / 0 said no.
   - status: INVITED (reply not decided), ACCEPTED, DECLINED, ATTENDED,
     CANCELLED.
   - dbo.notification + dbo.notification_read: the bell in the header.
     Rows are raised by the API (new invitation, time changed, cancelled)
     and by the backend scheduler (event tomorrow, starting soon). Read
     state is kept per user.
   - Permissions events.view / events.manage: the MLA's schedule says where
     they will be, so it is not shown to every role. ADMIN, MLA, PA get both,
     OFFICE_HEAD and OPERATOR get both, VIEWER and FIELD get neither.
   - dbo.vw_super_data gains the people who gave invitations (source EVENT).
   Run 011 first. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 012_events.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('dbo.event_type') IS NULL
  CREATE TABLE dbo.event_type (
    code       VARCHAR(32)   NOT NULL PRIMARY KEY,
    name_en    NVARCHAR(100) NOT NULL,
    name_mr    NVARCHAR(100) NULL,
    sort_order INT           NOT NULL,
    active     BIT           NOT NULL DEFAULT 1
  );
GO

MERGE dbo.event_type AS t
USING (VALUES
  ('WEDDING',     N'Wedding / family function',      N'लग्न / कौटुंबिक कार्यक्रम',   10),
  ('RELIGIOUS',   N'Religious / festival',           N'धार्मिक / उत्सव',             20),
  ('INAUGURATION',N'Inauguration / bhoomipujan',     N'उद्घाटन / भूमिपूजन',          30),
  ('PUBLIC',      N'Public function / felicitation', N'सार्वजनिक कार्यक्रम / सत्कार', 40),
  ('PARTY',       N'Party meeting / rally',          N'पक्ष बैठक / सभा',             50),
  ('SAMAJ',       N'Community (samaj) meeting',      N'समाज मेळावा',                 60),
  ('EDUCATION',   N'School / college function',      N'शाळा / महाविद्यालय कार्यक्रम', 70),
  ('SPORTS',      N'Sports / cultural',              N'क्रीडा / सांस्कृतिक',          80),
  ('CONDOLENCE',  N'Condolence visit',               N'सांत्वन भेट',                  85),
  ('OFFICIAL',    N'Government / official meeting',  N'शासकीय बैठक',                  88),
  ('OTHER',       N'Other',                          N'इतर',                         90)
) AS s (code, name_en, name_mr, sort_order)
ON t.code = s.code
WHEN NOT MATCHED THEN INSERT (code, name_en, name_mr, sort_order) VALUES (s.code, s.name_en, s.name_mr, s.sort_order);
GO

IF OBJECT_ID('dbo.event') IS NULL
  CREATE TABLE dbo.event (
    event_id          INT IDENTITY(1, 1) PRIMARY KEY,
    event_type        VARCHAR(32)    NOT NULL REFERENCES dbo.event_type(code),
    title             NVARCHAR(200)  NOT NULL,
    starts_at         DATETIME2(0)   NOT NULL,   -- UTC, like complaint times
    ends_at           DATETIME2(0)   NULL,
    venue             NVARCHAR(300)  NOT NULL,
    geo_code          VARCHAR(40)    NULL REFERENCES dbo.geo_node(code),  -- NULL: outside the constituency
    status            VARCHAR(12)    NOT NULL DEFAULT 'INVITED'
                      CONSTRAINT ck_event_status CHECK (status IN ('INVITED','ACCEPTED','DECLINED','ATTENDED','CANCELLED')),
    remind_minutes    INT            NOT NULL DEFAULT 60
                      CONSTRAINT ck_event_remind CHECK (remind_minutes BETWEEN 0 AND 1440),
    inviter_name      NVARCHAR(120)  NULL,
    inviter_org       NVARCHAR(200)  NULL,
    inviter_mobile    VARCHAR(200)   NULL,       -- encrypted by the API
    mobile_hash       VARBINARY(32)  NULL,
    mobile_last4      CHAR(4)        NULL,
    invited_on        DATE           NULL,
    contact_consent   BIT            NULL,
    contact_consent_at DATETIME2(0)  NULL,
    notes             NVARCHAR(1000) NULL,
    created_by        VARCHAR(20)    NULL REFERENCES dbo.app_user(code),
    created_at        DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
    updated_at        DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT ck_event_times CHECK (ends_at IS NULL OR ends_at >= starts_at)
  );
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_event_starts')
  CREATE INDEX ix_event_starts ON dbo.event(starts_at) INCLUDE (status, geo_code, event_type);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_event_mobile_hash')
  CREATE INDEX ix_event_mobile_hash ON dbo.event(mobile_hash) WHERE mobile_hash IS NOT NULL;
GO

/* One row per thing to tell the office. kind: INVITE_NEW, CHANGED, CANCELLED, REMINDER_DAY, REMINDER_SOON.
   for_starts_at: the start time the row was raised for, so a moved event gets fresh reminders. */
IF OBJECT_ID('dbo.notification') IS NULL
  CREATE TABLE dbo.notification (
    notification_id   INT IDENTITY(1, 1) PRIMARY KEY,
    kind              VARCHAR(20)    NOT NULL,
    title             NVARCHAR(200)  NOT NULL,
    detail            NVARCHAR(500)  NULL,
    link              VARCHAR(200)   NULL,
    event_id          INT            NULL REFERENCES dbo.event(event_id) ON DELETE CASCADE,
    geo_code          VARCHAR(40)    NULL,
    for_starts_at     DATETIME2(0)   NULL,
    created_by        VARCHAR(20)    NULL,
    created_at        DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME()
  );
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_notification_created')
  CREATE INDEX ix_notification_created ON dbo.notification(created_at DESC);
-- The scheduler can run in several API processes: one reminder per event, kind and start time
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ux_notification_reminder')
  CREATE UNIQUE INDEX ux_notification_reminder ON dbo.notification(event_id, kind, for_starts_at)
    WHERE kind IN ('REMINDER_DAY', 'REMINDER_SOON');
GO

IF OBJECT_ID('dbo.notification_read') IS NULL
  CREATE TABLE dbo.notification_read (
    notification_id   INT            NOT NULL REFERENCES dbo.notification(notification_id) ON DELETE CASCADE,
    user_code         VARCHAR(20)    NOT NULL REFERENCES dbo.app_user(code),
    read_at           DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_notification_read PRIMARY KEY (user_code, notification_id)
  );
GO

IF NOT EXISTS (SELECT 1 FROM dbo.permission WHERE code = 'events.view')
  INSERT INTO dbo.permission (code, description) VALUES ('events.view', N'See the MLA''s events, invitations and calendar');
IF NOT EXISTS (SELECT 1 FROM dbo.permission WHERE code = 'events.manage')
  INSERT INTO dbo.permission (code, description) VALUES ('events.manage', N'Add, change and delete events and invitations');
INSERT INTO dbo.role_permission (role_code, permission_code)
SELECT r.code, p.code
FROM dbo.role r CROSS JOIN dbo.permission p
WHERE r.code IN ('ADMIN', 'MLA', 'PA', 'OFFICE_HEAD', 'OPERATOR') AND p.code IN ('events.view', 'events.manage')
  AND NOT EXISTS (SELECT 1 FROM dbo.role_permission x WHERE x.role_code = r.code AND x.permission_code = p.code);
GO

-- People who invited the MLA join Super Data (source EVENT), on the day of the event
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
LEFT JOIN dbo.geo_node wg ON wg.code = wd.ward_code
UNION ALL
SELECT 'EVENT', CAST(e.event_id AS VARCHAR(30)), e.inviter_name,
       e.inviter_mobile, e.mobile_last4, e.mobile_hash,
       e.geo_code, COALESCE(g.name_en, e.venue), g.name_mr, wg.name_en,
       t.name_en, t.name_mr,
       CASE WHEN e.inviter_org IS NULL THEN e.title ELSE e.title + N' (' + e.inviter_org + N')' END,
       CAST(DATEADD(MINUTE, 330, e.starts_at) AS DATE),
       e.contact_consent
FROM dbo.event e
JOIN dbo.event_type t   ON t.code = e.event_type
LEFT JOIN dbo.geo_node g ON g.code = e.geo_code
OUTER APPLY dbo.fn_geo_ward(e.geo_code) wd
LEFT JOIN dbo.geo_node wg ON wg.code = wd.ward_code
WHERE e.inviter_name IS NOT NULL;
GO

UPDATE dbo.app_setting SET setting_value = '2.11.0' WHERE setting_key = 'schema_version';
GO
