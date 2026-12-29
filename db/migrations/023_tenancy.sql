/* =====================================================================
   023 – Ready for many offices
   - dbo.schema_migration: which scripts of db/migrations this database
     has had, so `python -m app.cli tenant migrate --all` brings every
     office's database up to date. Databases made before it are marked
     from their schema_version (2.22.0: 001-022 done).
   - Village spellings the family import knew from its code (checked by
     hand against the Collector's AC 217 map) become aliases of AC 217's
     villages in dbo.geo_alias, where every office keeps its own. Only
     added where those villages exist, so other offices get nothing.
   From now on a migration changes the schema or shared lists only; an
   office's own places and results come in its data pack
   (python -m app.cli tenant load-pack).
   Safe to run twice.
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('dbo.schema_migration') IS NULL
  CREATE TABLE dbo.schema_migration (
    name        VARCHAR(100)  NOT NULL PRIMARY KEY,
    applied_at  DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME()
  );
GO

INSERT INTO dbo.geo_alias (geo_code, alias, lang_code)
SELECT k.code, k.alias, 'EN'
FROM (VALUES ('ULB-SANGAMNER', N'Sangamner'),
             ('VIL-GHULEWADI', N'Navjivan Gruh Nirman Sanstha Ghulevadi'),  -- a housing society in Ghulewadi
             ('VIL-PEMGIRI', N'Pemagiri'),
             ('VIL-MIRPUR', N'Mirapur'),
             ('VIL-KHARE', N'Karhe'),
             ('VIL-SHIRASGOAN-DHUPE', N'Shirasgaon')) AS k (code, alias)
JOIN dbo.geo_node g ON g.code = k.code
WHERE NOT EXISTS (SELECT 1 FROM dbo.geo_alias a WHERE a.geo_code = k.code AND a.alias = k.alias);
GO

UPDATE dbo.app_setting SET setting_value = '2.23.0' WHERE setting_key = 'schema_version';
GO
