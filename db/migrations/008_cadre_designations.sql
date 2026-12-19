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
