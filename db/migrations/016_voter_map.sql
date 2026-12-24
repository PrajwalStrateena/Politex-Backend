/* =====================================================================
   016 – Voter map: which village each voter roll part belongs to
   - campaign.part_village: one row per part of the roll, pointing at a
     village or the Municipal Council in dbo.geo_node. The Voter map page
     guesses it from the section names printed in the part; a person
     confirms or changes it. Electors per village are the sum of their parts.
   - Campaign data like campaign.elector: only roles with campaign.view.
   Run 015 first. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 016_voter_map.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('campaign.part_village') IS NULL
  CREATE TABLE campaign.part_village (
    ac_no      INT           NOT NULL,
    part_no    INT           NOT NULL,
    geo_code   VARCHAR(40)   NOT NULL REFERENCES dbo.geo_node(code),
    set_by     VARCHAR(20)   NOT NULL REFERENCES dbo.app_user(code),
    set_at     DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_part_village PRIMARY KEY (ac_no, part_no)
  );
GO

UPDATE dbo.app_setting SET setting_value = '2.16.0' WHERE setting_key = 'schema_version';
GO
