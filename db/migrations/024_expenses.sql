/* =====================================================================
   024 – Expenses: money spent on an event or an election, and money
         handed over to someone for it
   - dbo.expense: one entry. kind SPENT (money paid out) or HANDED_OVER
     (cash given to a person, e.g. a karyakarta, to spend for it; person
     required). For an event of the calendar (event_id) or for an election
     (election_name, e.g. "Vidhan Sabha 2029"), never both.
   - Permissions: expenses.view (see entries and totals), expenses.manage
     (add, change, delete). Money is not shown to VIEWER or FIELD.
   An earlier, longer draft of this script (accounts, approvals, bills,
   rate list) is removed here when its tables are still empty.
   Run 023 first. Safe to run twice.
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

-- The earlier draft, only while nothing was entered in it (dynamic SQL: its tables may not exist)
IF OBJECT_ID('dbo.expense_account') IS NOT NULL
  EXEC (N'IF NOT EXISTS (SELECT 1 FROM dbo.expense) AND NOT EXISTS (SELECT 1 FROM dbo.expense_account)
  BEGIN
    DROP TABLE dbo.expense_bill;
    DROP TABLE dbo.expense;
    DROP TABLE dbo.expense_rate;
    DROP TABLE dbo.expense_account;
    DROP TABLE dbo.expense_head;
    DELETE FROM dbo.app_setting WHERE setting_key IN (''expense_cash_limit'', ''expense_limit_warn_pct'');
    DELETE FROM dbo.role_permission WHERE permission_code = ''expenses.approve'';
    DELETE FROM dbo.permission WHERE code = ''expenses.approve'';
  END');
GO

IF OBJECT_ID('dbo.expense') IS NULL
  CREATE TABLE dbo.expense (
    expense_id     INT IDENTITY(1, 1) PRIMARY KEY,
    kind           VARCHAR(12)    NOT NULL
                   CONSTRAINT ck_expense_kind CHECK (kind IN ('SPENT', 'HANDED_OVER')),
    event_id       INT            NULL REFERENCES dbo.event(event_id),
    election_name  NVARCHAR(100)  NULL,
    amount         DECIMAL(14, 2) NOT NULL CONSTRAINT ck_expense_amount CHECK (amount > 0),
    spent_on       DATE           NOT NULL,
    person         NVARCHAR(150)  NULL,          -- paid to (optional) / handed over to (required)
    note           NVARCHAR(300)  NULL,
    created_by     VARCHAR(20)    NULL REFERENCES dbo.app_user(code),
    created_at     DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
    updated_at     DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT ck_expense_for CHECK ((event_id IS NOT NULL AND election_name IS NULL)
                                  OR (event_id IS NULL AND election_name IS NOT NULL)),
    CONSTRAINT ck_expense_person CHECK (kind = 'SPENT' OR person IS NOT NULL)
  );
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_expense_event')
  CREATE INDEX ix_expense_event ON dbo.expense (event_id) INCLUDE (amount, kind);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_expense_election')
  CREATE INDEX ix_expense_election ON dbo.expense (election_name) INCLUDE (amount, kind);
GO

MERGE dbo.permission AS t
USING (VALUES ('expenses.view', N'See money spent and handed over for events and elections'),
              ('expenses.manage', N'Add, change and delete expenses')) AS s (code, description)
ON t.code = s.code
WHEN NOT MATCHED THEN INSERT (code, description) VALUES (s.code, s.description);
INSERT INTO dbo.role_permission (role_code, permission_code)
SELECT r.code, p.code
FROM dbo.role r CROSS JOIN dbo.permission p
WHERE r.code IN ('ADMIN', 'MLA', 'PA', 'OFFICE_HEAD', 'OPERATOR') AND p.code IN ('expenses.view', 'expenses.manage')
  AND NOT EXISTS (SELECT 1 FROM dbo.role_permission x WHERE x.role_code = r.code AND x.permission_code = p.code);
GO

UPDATE dbo.app_setting SET setting_value = '2.24.0' WHERE setting_key = 'schema_version';
GO
