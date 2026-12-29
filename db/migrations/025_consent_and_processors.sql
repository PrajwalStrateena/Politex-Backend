/* =====================================================================
   025 – Consent at intake (P01) and the list of data processors (P03)
   - dbo.complaint gains two opt-ins next to the consent to handle the
     complaint (consent_basis, 002): consent_updates (status updates by
     SMS / WhatsApp) and consent_newsletter (news from the MLA office),
     NULL = not asked, 1 = yes, 0 = no; consent_taken_by records who asked.
     Each complaint keeps the notice version it was taken under (002).
   - The privacy notice (Marathi and English) now names the three uses
     separately and says the data is not used for elections. Version
     2026-12-26-draft: still a draft until the legal review (H12). Only a
     notice still worded as the 002 draft is replaced, so an office's own
     wording is kept.
   - app_setting.setting_value becomes NVARCHAR(MAX) (the notice is longer).
   - app_setting data_processors: the companies that process citizens'
     data for the office (AI, WhatsApp, speech, hosting), with where they
     process it and whether a written contract is signed. Edited under
     Administration > Privacy; the public list is shown to citizens.
   Run 024 first. Safe to run twice.
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

-- Room for the longer notice and the processor list (was NVARCHAR(400))
IF COL_LENGTH('dbo.app_setting', 'setting_value') <> -1
  ALTER TABLE dbo.app_setting ALTER COLUMN setting_value NVARCHAR(MAX) NOT NULL;
GO

IF COL_LENGTH('dbo.complaint', 'consent_updates') IS NULL
  ALTER TABLE dbo.complaint ADD
    consent_updates     BIT          NULL,
    consent_newsletter  BIT          NULL,
    consent_taken_by    VARCHAR(20)  NULL CONSTRAINT fk_complaint_consent_by REFERENCES dbo.app_user(code);
GO

UPDATE dbo.app_setting SET setting_value = N'आमदार कार्यालय आपले नाव, मोबाईल क्रमांक, पत्ता आणि तक्रार संबंधित शासकीय कार्यालयाकडे आपल्या तक्रारीचा पाठपुरावा करण्यासाठी वापरेल. आपली परवानगी असल्यास आपल्या तक्रारीची स्थिती आम्ही SMS किंवा WhatsApp द्वारे कळवू, आणि आपण स्वतंत्रपणे होकार दिल्यासच आमदार कार्यालयाच्या बातम्या पाठवू. आपली माहिती निवडणूक किंवा प्रचारासाठी वापरली जाणार नाही आणि ही प्रणाली चालवण्यास मदत करणाऱ्या, कार्यालयाने जाहीर केलेल्या सेवा पुरवठादारांव्यतिरिक्त इतर कोणालाही दिली जाणार नाही. आपली माहिती काढून टाकण्यासाठी आपण कधीही आमदार कार्यालयाशी संपर्क साधू शकता.'
WHERE setting_key = 'privacy_notice_mr' AND setting_value LIKE N'आमदार कार्यालय आपले नाव, मोबाईल क्रमांक, पत्ता आणि तक्रार केवळ%';

UPDATE dbo.app_setting SET setting_value = N'The MLA office will use your name, mobile number, address and complaint to follow up your complaint with the government office concerned. If you allow it, we will send you updates on your complaint by SMS or WhatsApp, and only if you agree separately, news from the MLA office. Your details will not be used for elections or campaigning, and will not be given to anyone other than the service providers the office lists, which help run this system. You can ask the MLA office to remove your details at any time.'
WHERE setting_key = 'privacy_notice_en' AND setting_value LIKE N'The MLA office will use your name, mobile number, address and complaint only to follow up%';

UPDATE dbo.app_setting SET setting_value = N'2026-12-26-draft'
WHERE setting_key = 'privacy_notice_version' AND setting_value = N'2026-12-draft';

IF NOT EXISTS (SELECT 1 FROM dbo.app_setting WHERE setting_key = 'data_processors')
  INSERT INTO dbo.app_setting (setting_key, setting_value, description) VALUES ('data_processors', N'[]',
    N'Companies that process citizens'' data for the office, as JSON (Administration > Privacy)');
GO

UPDATE dbo.app_setting SET setting_value = '2.25.0' WHERE setting_key = 'schema_version';
GO
