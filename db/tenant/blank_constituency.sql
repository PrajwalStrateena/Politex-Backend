/* =====================================================================
   Blank office: removes the data of 217 – Sangamner from a database just
   built from politex_schema_and_seed.sql and db/migrations, leaving the
   schema and the lists every office shares: roles and permissions,
   complaint statuses, priorities, categories, languages, geography
   levels, parties, event and work types, alert rules, cleaning rules.
   Offices (departments) keep their kind but lose the place name; an
   office's own list comes in its data pack.
   Run only by `python -m app.cli tenant create`, on a new database. It
   refuses a database with users, complaints or families.
   ===================================================================== */
SET NOCOUNT ON;
SET XACT_ABORT ON;
GO

IF EXISTS (SELECT 1 FROM dbo.app_user) OR EXISTS (SELECT 1 FROM dbo.complaint)
   OR EXISTS (SELECT 1 FROM campaign.family) OR EXISTS (SELECT 1 FROM campaign.elector)
  THROW 50090, 'This database is in use (users, complaints, families or voters). Not blanked.', 1;
GO

BEGIN TRANSACTION;

IF OBJECT_ID('campaign.family_first_load_backup') IS NOT NULL DELETE FROM campaign.family_first_load_backup;
DELETE FROM campaign.part_village;
DELETE FROM dbo.ac_village;
DELETE FROM dbo.revenue_circle;
DELETE FROM dbo.geo_alias;
-- Children before parents
UPDATE dbo.geo_node SET parent_code = NULL;
DELETE FROM dbo.geo_node;

DELETE FROM dbo.booth_candidate_votes;
DELETE FROM dbo.booth_result;
DELETE FROM dbo.election_candidate;
DELETE FROM dbo.election;
DELETE FROM dbo.representative;
DELETE FROM dbo.pc_segment;
DELETE FROM dbo.constituency_fact;
DELETE FROM dbo.data_source;
DELETE FROM dbo.constituency;

UPDATE d SET name_en = n.name_en, name_mr = NULL, name_hi = NULL, head_name = NULL, email = NULL, phone = NULL,
             updated_at = SYSUTCDATETIME()
FROM dbo.department d
JOIN (VALUES ('DEP-AGRI', N'Taluka Agriculture Office'),
             ('DEP-HEALTH', N'Sub-District Hospital'),
             ('DEP-IRRIGATION', N'Water Resources Department (canals)'),
             ('DEP-MSEDCL', N'Electricity distribution (MSEDCL)'),
             ('DEP-NP', N'Municipal Council'),
             ('DEP-POLICE', N'Police (sub-division)'),
             ('DEP-PS', N'Panchayat Samiti'),
             ('DEP-PWD', N'Public Works Department'),
             ('DEP-SUPPLY', N'Supply (Ration) Branch, Tahsil Office'),
             ('DEP-TAHSIL', N'Tahsil Office'),
             ('DEP-WCD', N'Child Development Project Office (ICDS)'),
             ('DEP-ZP-WATER', N'ZP Rural Water Supply')) AS n (code, name_en) ON n.code = d.code;

UPDATE dbo.app_setting SET setting_value = '' WHERE setting_key = 'constituency_code';

COMMIT;
GO
