/* =====================================================================
   031 – Consent taken by default (office decision, 28 Dec 2026)
   The MLA office treats every citizen who comes to it as agreeing to be
   helped and contacted, so the forms no longer ask. This is recorded as
   what it is: consent_basis 'OFFICE_DEFAULT' ("taken by default, office
   policy"), not as consent the citizen gave in words, so the records stay
   true. A citizen who later says No on a call is still recorded as No
   (contact_consent = 0) and those answers are never overwritten.
   - complaint: consent_basis may be OFFICE_DEFAULT; new complaints default
     to it, with updates and office news on, and agreeing to be called.
   - work_record, event: agreeing to be called by default.
   - Existing rows: blanks become the default; every recorded answer
     (including No) is kept.
   Run 030 first. Safe to run twice.
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'ck_complaint_consent'
           AND definition NOT LIKE '%OFFICE_DEFAULT%')
  ALTER TABLE dbo.complaint DROP CONSTRAINT ck_complaint_consent;
GO
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'ck_complaint_consent')
  ALTER TABLE dbo.complaint ADD CONSTRAINT ck_complaint_consent
    CHECK (consent_basis IN ('CONSENT', 'VERBAL_CONSENT', 'NO_PERSONAL_DATA', 'OFFICE_DEFAULT'));
GO

-- Defaults for rows written without these columns (imports, other screens)
IF NOT EXISTS (SELECT 1 FROM sys.default_constraints WHERE name = 'df_complaint_consent_basis')
  ALTER TABLE dbo.complaint ADD CONSTRAINT df_complaint_consent_basis DEFAULT 'OFFICE_DEFAULT' FOR consent_basis;
IF NOT EXISTS (SELECT 1 FROM sys.default_constraints WHERE name = 'df_complaint_consent_at')
  ALTER TABLE dbo.complaint ADD CONSTRAINT df_complaint_consent_at DEFAULT SYSUTCDATETIME() FOR consent_at;
IF NOT EXISTS (SELECT 1 FROM sys.default_constraints WHERE name = 'df_complaint_consent_updates')
  ALTER TABLE dbo.complaint ADD CONSTRAINT df_complaint_consent_updates DEFAULT 1 FOR consent_updates;
IF NOT EXISTS (SELECT 1 FROM sys.default_constraints WHERE name = 'df_complaint_consent_newsletter')
  ALTER TABLE dbo.complaint ADD CONSTRAINT df_complaint_consent_newsletter DEFAULT 1 FOR consent_newsletter;
IF NOT EXISTS (SELECT 1 FROM sys.default_constraints WHERE name = 'df_complaint_contact_consent')
  ALTER TABLE dbo.complaint ADD CONSTRAINT df_complaint_contact_consent DEFAULT 1 FOR contact_consent;
IF NOT EXISTS (SELECT 1 FROM sys.default_constraints WHERE name = 'df_work_record_contact_consent')
  ALTER TABLE dbo.work_record ADD CONSTRAINT df_work_record_contact_consent DEFAULT 1 FOR contact_consent;
IF NOT EXISTS (SELECT 1 FROM sys.default_constraints WHERE name = 'df_event_contact_consent')
  ALTER TABLE dbo.event ADD CONSTRAINT df_event_contact_consent DEFAULT 1 FOR contact_consent;
GO

-- Existing rows: only blanks are filled; a recorded answer, including No, stays
UPDATE dbo.complaint SET consent_basis = 'OFFICE_DEFAULT', consent_at = COALESCE(consent_at, created_at)
WHERE consent_basis IS NULL AND anonymised_at IS NULL;
UPDATE dbo.complaint SET consent_updates = 1 WHERE consent_updates IS NULL AND consent_basis <> 'NO_PERSONAL_DATA';
UPDATE dbo.complaint SET consent_newsletter = 1 WHERE consent_newsletter IS NULL AND consent_basis <> 'NO_PERSONAL_DATA';
UPDATE dbo.complaint SET contact_consent = 1, contact_consent_at = SYSUTCDATETIME()
WHERE contact_consent IS NULL AND consent_basis <> 'NO_PERSONAL_DATA';
UPDATE dbo.work_record SET contact_consent = 1, contact_consent_at = SYSUTCDATETIME() WHERE contact_consent IS NULL;
UPDATE dbo.event SET contact_consent = 1, contact_consent_at = SYSUTCDATETIME()
WHERE contact_consent IS NULL AND inviter_name IS NOT NULL;
GO
