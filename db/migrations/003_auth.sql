/* =====================================================================
   003 – Sign-in, sessions, access control and audit
   Password lockout, server-side sessions (only token hashes are stored),
   an area limit for field staff, the users.manage permission and a
   System administrator role, and more audit actions. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 003_auth.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

-- Sign-in state on each user. password_hash already exists (scrypt, set by the backend).
IF COL_LENGTH('dbo.app_user', 'failed_logins') IS NULL
  ALTER TABLE dbo.app_user ADD
    failed_logins        INT          NOT NULL CONSTRAINT df_app_user_failed DEFAULT 0,
    locked_until         DATETIME2(0) NULL,
    must_change_password BIT          NOT NULL CONSTRAINT df_app_user_mustchange DEFAULT 1,
    password_changed_at  DATETIME2(0) NULL,
    -- Field staff see only complaints inside this place (and the places under it). NULL = whole constituency.
    geo_scope            VARCHAR(40)  NULL CONSTRAINT fk_app_user_geo_scope REFERENCES dbo.geo_node(code);
GO

-- Server-side sessions. The browser holds a random token; only its SHA-256 is stored here.
IF OBJECT_ID('dbo.auth_session') IS NULL
CREATE TABLE dbo.auth_session (
  session_id   BIGINT IDENTITY(1,1) PRIMARY KEY,
  token_hash   CHAR(64)      NOT NULL CONSTRAINT uq_auth_session_token UNIQUE,
  user_code    VARCHAR(20)   NOT NULL REFERENCES dbo.app_user(code),
  created_at   DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME(),
  last_seen_at DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME(),
  expires_at   DATETIME2(0)  NOT NULL,
  revoked_at   DATETIME2(0)  NULL,
  ip_address   VARCHAR(45)   NULL,
  user_agent   NVARCHAR(300) NULL
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_auth_session_user')
  CREATE INDEX ix_auth_session_user ON dbo.auth_session(user_code, revoked_at);
GO

-- Audit: sign-ins, number reveals and password changes too (action names up to 20 characters)
DECLARE @ck SYSNAME = (SELECT name FROM sys.check_constraints
                       WHERE parent_object_id = OBJECT_ID('dbo.audit_log') AND definition LIKE '%action%');
IF @ck IS NOT NULL AND (@ck <> 'ck_audit_log_action' OR COL_LENGTH('dbo.audit_log', 'action') < 20)
  EXEC ('ALTER TABLE dbo.audit_log DROP CONSTRAINT ' + @ck);
IF COL_LENGTH('dbo.audit_log', 'action') < 20
  ALTER TABLE dbo.audit_log ALTER COLUMN action VARCHAR(20) NOT NULL;
IF OBJECT_ID('dbo.ck_audit_log_action') IS NULL
  ALTER TABLE dbo.audit_log ADD CONSTRAINT ck_audit_log_action CHECK (action IN
    ('INSERT', 'UPDATE', 'DELETE', 'IMPORT', 'LOGIN', 'LOGIN_FAILED', 'LOGOUT', 'REVEAL',
     'PASSWORD_CHANGE', 'PASSWORD_RESET', 'DENIED'));
GO
IF COL_LENGTH('dbo.audit_log', 'ip_address') IS NULL
  ALTER TABLE dbo.audit_log ADD ip_address VARCHAR(45) NULL;
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_audit_log_record')
  CREATE INDEX ix_audit_log_record ON dbo.audit_log(table_name, record_key, created_at);
GO

-- Managing staff accounts is its own permission, and a System administrator role holds everything
IF NOT EXISTS (SELECT 1 FROM dbo.permission WHERE code = 'users.manage')
  INSERT INTO dbo.permission (code, description) VALUES ('users.manage', N'Create staff accounts, set roles and reset passwords');
IF NOT EXISTS (SELECT 1 FROM dbo.role WHERE code = 'ADMIN')
  INSERT INTO dbo.role (code, name_en) VALUES ('ADMIN', N'System administrator');
INSERT INTO dbo.role_permission (role_code, permission_code)
SELECT r.code, p.code
FROM dbo.role r CROSS JOIN dbo.permission p
WHERE r.code IN ('ADMIN', 'MLA', 'PA')
  AND NOT EXISTS (SELECT 1 FROM dbo.role_permission x WHERE x.role_code = r.code AND x.permission_code = p.code);
GO

/* A place and every place under it: used to limit field staff to their area */
CREATE OR ALTER FUNCTION dbo.fn_geo_descendants (@code VARCHAR(40))
RETURNS TABLE
AS
RETURN
  WITH down AS (
    SELECT g.code FROM dbo.geo_node g WHERE g.code = @code
    UNION ALL
    SELECT c.code FROM dbo.geo_node c JOIN down d ON c.parent_code = d.code
  )
  SELECT code FROM down;
GO

UPDATE dbo.app_setting SET setting_value = '2.2.0' WHERE setting_key = 'schema_version';
GO
