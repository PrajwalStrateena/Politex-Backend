/* =====================================================================
   027 – AI suggestions queue (P04)
   - dbo.ai_suggestion: every answer an AI model gives inside the screens
     (complaint triage, citizen status message, event message, briefing):
     which model and prompt version, tokens and cost, the model's own
     confidence where it gives one, and what it suggested. The AI never
     edits a record: staff apply a suggestion themselves.
   - outcome: what staff did with it, ACCEPTED (used as it was), EDITED
     (used after changes), REJECTED (not used); NULL while undecided. The
     final text or values are kept beside the suggestion, so accept and
     edit rates can be measured per task and model (E03). Each decision is
     also in the audit log.
   - Text kept here never holds a citizen's name or number: the model only
     saw redacted text, and event messages are kept with the name slot.
   Run 026 first. Safe to run twice.
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('dbo.ai_suggestion') IS NULL
  CREATE TABLE dbo.ai_suggestion (
    suggestion_id   INT IDENTITY(1, 1) PRIMARY KEY,
    task            VARCHAR(20)     NOT NULL
                    CONSTRAINT ck_ai_suggestion_task CHECK (task IN ('COMPLAINT_TRIAGE', 'CITIZEN_REPLY',
                                                                     'EVENT_MESSAGE', 'BRIEFING')),
    record_table    VARCHAR(40)     NOT NULL,
    record_key      VARCHAR(64)     NOT NULL,   -- ticket, event id, ward; 'new' until the complaint is saved
    provider        NVARCHAR(60)    NOT NULL,
    model           NVARCHAR(100)   NOT NULL,
    on_this_computer BIT            NOT NULL,
    prompt_version  VARCHAR(40)     NOT NULL,
    tokens_in       INT             NOT NULL DEFAULT 0,
    tokens_out      INT             NOT NULL DEFAULT 0,
    cost_inr        DECIMAL(10, 4)  NOT NULL DEFAULT 0,
    confidence      DECIMAL(4, 3)   NULL CONSTRAINT ck_ai_suggestion_conf CHECK (confidence BETWEEN 0 AND 1),
    suggestion      NVARCHAR(MAX)   NOT NULL,   -- JSON
    outcome         VARCHAR(10)     NULL
                    CONSTRAINT ck_ai_suggestion_outcome CHECK (outcome IN ('ACCEPTED', 'EDITED', 'REJECTED')),
    final_value     NVARCHAR(MAX)   NULL,       -- JSON: what staff used
    decided_by      VARCHAR(20)     NULL REFERENCES dbo.app_user(code),
    decided_at      DATETIME2(0)    NULL,
    created_by      VARCHAR(20)     NULL REFERENCES dbo.app_user(code),
    created_at      DATETIME2(0)    NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT ck_ai_suggestion_json CHECK (ISJSON(suggestion) = 1 AND (final_value IS NULL OR ISJSON(final_value) = 1))
  );
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_ai_suggestion_task')
  CREATE INDEX ix_ai_suggestion_task ON dbo.ai_suggestion (task, created_at) INCLUDE (outcome, model, cost_inr);
GO

UPDATE dbo.app_setting SET setting_value = '2.27.0' WHERE setting_key = 'schema_version';
GO
