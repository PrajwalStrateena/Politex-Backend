/* =====================================================================
   022 – Families: address, locality and the whole export
   - campaign.family gains the head's address as the export prints it
     (address), the locality read from it (locality: the vasti, wadi, mala,
     gaothan or landmark, with the village name taken off).
   - The first load (019) read only family IDs starting "SMF" and shifted
     mobiles and member counts between neighbouring rows. The table is
     reloaded from the whole export with `python -m app.cli import-families`;
     the rows of the first load are kept in campaign.family_load1 for checking.
   Run 019 first. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 022_family_localities.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF COL_LENGTH('campaign.family', 'address') IS NULL
  ALTER TABLE campaign.family ADD
    address       NVARCHAR(200)  NULL,
    locality      NVARCHAR(150)  NULL;
GO
IF OBJECT_ID('campaign.family_load1') IS NULL
  SELECT * INTO campaign.family_load1 FROM campaign.family;
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_family_locality')
  CREATE INDEX ix_family_locality ON campaign.family (geo_code, locality) INCLUDE (members, male, female, mobile_last4);
GO

UPDATE dbo.app_setting SET setting_value = '2.22.0' WHERE setting_key = 'schema_version';
GO
