/* =====================================================================
   032 – Clearer names for three confusing objects
   - dbo.work_group -> dbo.scheme_work, its key group_id -> scheme_work_id,
     and work_record.group_id -> scheme_work_id: "group" said nothing; this
     is one piece of scheme work that helped many people (029).
   - dbo.party.is_alliance_member_note -> note: it is a free-text note, not
     a yes/no "is_..." flag.
   - campaign.family_load1 -> campaign.family_first_load_backup: a copy of
     the first (wrong) family load kept for checking (022).
   sp_rename keeps data, keys and the purpose wall's DENY permissions. The
   Super Data view reads scheme_work, so it is redefined (ALTER keeps its
   permissions).
   Run 031 first. Safe to run twice.
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('dbo.work_group') IS NOT NULL AND OBJECT_ID('dbo.scheme_work') IS NULL
  EXEC sp_rename 'dbo.work_group', 'scheme_work';
GO
IF COL_LENGTH('dbo.scheme_work', 'group_id') IS NOT NULL
  EXEC sp_rename 'dbo.scheme_work.group_id', 'scheme_work_id', 'COLUMN';
IF COL_LENGTH('dbo.work_record', 'group_id') IS NOT NULL
  EXEC sp_rename 'dbo.work_record.group_id', 'scheme_work_id', 'COLUMN';
IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_work_record_group')
  EXEC sp_rename 'dbo.work_record.ix_work_record_group', 'ix_work_record_scheme_work', 'INDEX';
IF OBJECT_ID('dbo.fk_work_record_group') IS NOT NULL
  EXEC sp_rename 'dbo.fk_work_record_group', 'fk_work_record_scheme_work';
GO

IF COL_LENGTH('dbo.party', 'is_alliance_member_note') IS NOT NULL
  EXEC sp_rename 'dbo.party.is_alliance_member_note', 'note', 'COLUMN';
GO

IF OBJECT_ID('campaign.family_load1') IS NOT NULL AND OBJECT_ID('campaign.family_first_load_backup') IS NULL
  EXEC sp_rename 'campaign.family_load1', 'family_first_load_backup';
GO

-- People who invited the MLA join Super Data (source EVENT), on the day of the event; a beneficiary of scheme
-- work shows the scheme; only people with a name and a mobile (030)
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
WHERE v.status_code IN ('RESOLVED', 'CLOSED') AND v.anonymised_at IS NULL
  AND NULLIF(LTRIM(v.citizen_name), N'') IS NOT NULL AND c.citizen_mobile IS NOT NULL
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
LEFT JOIN dbo.scheme_work grp ON grp.scheme_work_id = w.scheme_work_id
OUTER APPLY dbo.fn_geo_ward(w.geo_code) wd
LEFT JOIN dbo.geo_node wg ON wg.code = wd.ward_code
WHERE w.person_mobile IS NOT NULL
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
WHERE NULLIF(LTRIM(e.inviter_name), N'') IS NOT NULL AND e.inviter_mobile IS NOT NULL;
GO
