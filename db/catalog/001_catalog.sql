/* =====================================================================
   Catalog database: the offices (tenants) one Politex installation serves
   - dbo.tenant: one row per politician's office. Each office has its own
     database (db_name, same schema as Politex), its own folder for files
     and its own encryption key (app/core/tenancy.py). The catalog holds no
     citizen, voter or complaint data, only how to reach each office.
   - hostnames: web addresses that open the office, comma separated
     (sangamner.politex.in, office.example.org). <code>.<TENANT_BASE_DOMAIN>
     works without listing it.
   - status: ACTIVE, SUSPENDED (subscription lapsed: the app refuses
     requests, the data is kept), ARCHIVED (left; data kept until deleted).
   Created by: python -m app.cli tenant init-catalog. Safe to run twice.
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('dbo.tenant') IS NULL
  CREATE TABLE dbo.tenant (
    code            VARCHAR(32)     NOT NULL PRIMARY KEY,
    display_name    NVARCHAR(200)   NOT NULL,
    db_name         NVARCHAR(128)   NOT NULL,
    hostnames       NVARCHAR(1000)  NULL,
    status          VARCHAR(12)     NOT NULL DEFAULT 'ACTIVE'
                    CONSTRAINT ck_tenant_status CHECK (status IN ('ACTIVE', 'SUSPENDED', 'ARCHIVED')),
    storage_dir     NVARCHAR(400)   NULL,     -- NULL: <TENANT_STORAGE_ROOT>/<code>
    pii_key_file    NVARCHAR(400)   NULL,     -- NULL: <TENANT_SECRETS_ROOT>/<code>/pii.key
    plan_name       NVARCHAR(60)    NULL,
    paid_until      DATE            NULL,
    contact_name    NVARCHAR(150)   NULL,
    contact_email   NVARCHAR(200)   NULL,
    contact_phone   VARCHAR(32)     NULL,
    notes           NVARCHAR(1000)  NULL,
    created_at      DATETIME2(0)    NOT NULL DEFAULT SYSUTCDATETIME(),
    updated_at      DATETIME2(0)    NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT uq_tenant_db UNIQUE (db_name)
  );
GO

-- What was done to offices from the command line (created, suspended, migrated, data loaded)
IF OBJECT_ID('dbo.tenant_log') IS NULL
  CREATE TABLE dbo.tenant_log (
    log_id      INT IDENTITY(1,1) PRIMARY KEY,
    tenant_code VARCHAR(32)     NOT NULL,
    action      VARCHAR(40)     NOT NULL,
    detail      NVARCHAR(2000)  NULL,
    done_by     NVARCHAR(128)   NOT NULL DEFAULT SUSER_SNAME(),
    done_at     DATETIME2(0)    NOT NULL DEFAULT SYSUTCDATETIME()
  );
GO
