/* =====================================================================
   029 – Scheme work: one piece of work, many people helped
   - dbo.work_group: work the MLA office got done that benefited several
     people at once, e.g. "PM Awas Yojana: 10 houses sanctioned in
     Talegaon" or "Ladki Bahin forms filled at the camp". Its scheme or
     title, type, date, main village and details.
   - work_record.group_id: each beneficiary is still one Work done row
     (with their own name, mobile and village), linked to the group, so
     every one of them is in Super Data for calls at election time.
   - vw_super_data: a beneficiary of scheme work shows the scheme's title
     as what was done. ALTER keeps the purpose wall's DENY on the view.
   - Casework side of the purpose wall: dbo.work_group is denied to
     politex_campaign like dbo.work_record (026).
   Run 028 first. Safe to run twice.
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('dbo.work_group') IS NULL
  CREATE TABLE dbo.work_group (
    group_id      INT IDENTITY(1, 1) PRIMARY KEY,
    work_type     VARCHAR(32)    NOT NULL REFERENCES dbo.work_type(code),
    title         NVARCHAR(150)  NOT NULL,   -- the scheme or work, e.g. "PM Awas Yojana – houses sanctioned"
    description   NVARCHAR(1000) NOT NULL,
    geo_code      VARCHAR(40)    NOT NULL REFERENCES dbo.geo_node(code),
    work_date     DATE           NOT NULL,
    created_by    VARCHAR(20)    NULL REFERENCES dbo.app_user(code),
    created_at    DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME()
  );
GO

IF COL_LENGTH('dbo.work_record', 'group_id') IS NULL
  ALTER TABLE dbo.work_record ADD group_id INT NULL CONSTRAINT fk_work_record_group REFERENCES dbo.work_group(group_id);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_work_record_group')
  CREATE INDEX ix_work_record_group ON dbo.work_record(group_id);
GO

IF DATABASE_PRINCIPAL_ID('politex_campaign') IS NOT NULL
  DENY SELECT, INSERT, UPDATE, DELETE ON OBJECT::dbo.work_group TO politex_campaign;
GO

-- People who invited the MLA join Super Data (source EVENT), on the day of the event; a beneficiary of scheme
-- work shows the scheme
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
       COALESCE(grp.title, t.name_en), CASE WHEN grp.title IS NULL THEN t.name_mr ELSE grp.title END,
       w.description,
       w.work_date,
       w.contact_consent
FROM dbo.work_record w
JOIN dbo.work_type t ON t.code = w.work_type
JOIN dbo.geo_node g  ON g.code = w.geo_code
LEFT JOIN dbo.work_group grp ON grp.group_id = w.group_id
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
