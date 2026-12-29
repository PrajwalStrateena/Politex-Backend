/* =====================================================================
   028 – Local bodies: voters by Zilla Parishad gat, Panchayat Samiti gan
         and Nagar Parishad prabhag
   - The gats, gans and prabhags are places in dbo.geo_node: a ZP gat
     (level zp_group) under its tehsil, a PS gan (ps_gan) under its gat,
     a prabhag under its Municipal Council (ulb). The State Election
     Commission publishes them before each local election; the office
     enters them in the Voter roll, or loads them with the data pack
     (local_bodies.csv).
   - campaign.village_gan: the PS gan each village votes in. Its gat
     follows from the gan.
   - campaign.part_prabhag: the prabhag a part of the town's roll belongs
     to (a Municipal Council's roll is split by part, not by village).
   - Campaign side of the purpose wall: the campaign schema is already
     denied to politex_casework (026).
   Run 027 first. Safe to run twice.
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('campaign.village_gan') IS NULL
  CREATE TABLE campaign.village_gan (
    geo_code    VARCHAR(40)   NOT NULL CONSTRAINT pk_village_gan PRIMARY KEY
                CONSTRAINT fk_village_gan_village REFERENCES dbo.geo_node (code),
    gan_code    VARCHAR(40)   NOT NULL CONSTRAINT fk_village_gan_gan REFERENCES dbo.geo_node (code),
    set_by      VARCHAR(40)   NULL,
    set_at      DATETIME2(0)  NOT NULL CONSTRAINT df_village_gan_at DEFAULT SYSUTCDATETIME()
  );
GO

IF OBJECT_ID('campaign.part_prabhag') IS NULL
  CREATE TABLE campaign.part_prabhag (
    ac_no         INT           NOT NULL,
    part_no       INT           NOT NULL,
    prabhag_code  VARCHAR(40)   NOT NULL CONSTRAINT fk_part_prabhag_prabhag REFERENCES dbo.geo_node (code),
    set_by        VARCHAR(40)   NULL,
    set_at        DATETIME2(0)  NOT NULL CONSTRAINT df_part_prabhag_at DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_part_prabhag PRIMARY KEY (ac_no, part_no)
  );
GO

UPDATE dbo.geo_level SET label = 'Zilla Parishad gat' WHERE code = 'zp_group' AND label <> 'Zilla Parishad gat';
UPDATE dbo.geo_level SET label = 'Panchayat Samiti gan' WHERE code = 'ps_gan' AND label <> 'Panchayat Samiti gan';
UPDATE dbo.geo_level SET label = 'Nagar Parishad prabhag' WHERE code = 'prabhag' AND label <> 'Nagar Parishad prabhag';
GO
