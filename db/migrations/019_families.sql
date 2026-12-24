/* =====================================================================
   019 – Families: the family list from the office's voter software
   - campaign.family: one row per family as exported by the voter
     software ("MLABO Voter Address Family" report): family ID, head of
     family, head's mobile, village and member counts. Campaign data like
     campaign.elector: only roles with campaign.view, never joined with
     complaints, Work done, events or Super Data (tracker task P02).
   - The mobile is encrypted by the API (pii.encrypt) with a keyed hash and
     the last 4 digits, like complaint mobiles. Full numbers only for
     pii.reveal; every page that shows them is audited.
   - village_raw keeps the spelling of the export; geo_code is the village
     it was matched to (NULL: no village in the export, or not matched).
   Loaded with: python -m app.cli import-families <families_flat.csv>
   Run 018 first. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 019_families.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('campaign.family') IS NULL
  CREATE TABLE campaign.family (
    family_id     VARCHAR(20)     NOT NULL PRIMARY KEY,
    head_name     NVARCHAR(150)   NOT NULL,
    head_mobile   NVARCHAR(400)   NULL,           -- encrypted
    mobile_hash   VARBINARY(32)   NULL,
    mobile_last4  CHAR(4)         NULL,
    village_raw   NVARCHAR(120)   NULL,
    geo_code      VARCHAR(40)     NULL REFERENCES dbo.geo_node(code),
    members       INT             NULL,           -- NULL: blank in the export
    male          INT             NULL,
    female        INT             NULL,
    source_file   NVARCHAR(260)   NOT NULL,
    loaded_by     VARCHAR(20)     NULL REFERENCES dbo.app_user(code),
    loaded_at     DATETIME2(0)    NOT NULL DEFAULT SYSUTCDATETIME()
  );
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_family_geo')
  CREATE INDEX ix_family_geo ON campaign.family (geo_code) INCLUDE (members, male, female, mobile_last4);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_family_mobile')
  CREATE INDEX ix_family_mobile ON campaign.family (mobile_hash);
GO

UPDATE dbo.app_setting SET setting_value = '2.19.0' WHERE setting_key = 'schema_version';
GO
