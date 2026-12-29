/* =====================================================================
   030 – Super Data lists only people who can be called
   - Super Data is the list the office calls (e.g. at election time), so a
     person is in it only with both a name and a mobile number. The forms
     now require both for complaints, Work done and event inviters; older
     rows without one (and imported complaints) stay where they are and
     simply do not appear in Super Data.
   - ALTER keeps the purpose wall's DENY on the view (026).
   Run 029 first. Safe to run twice.
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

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
LEFT JOIN dbo.work_group grp ON grp.group_id = w.group_id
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
