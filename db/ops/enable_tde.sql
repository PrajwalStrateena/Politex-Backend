/* =====================================================================
   Transparent Data Encryption (TDE) for the Politex database
   The data and log files, and every backup of them, are encrypted on disk.
   Needs SQL Server 2019+ Standard or Enterprise (or Developer); Express
   does not support TDE.

   Run once, as a sysadmin, on the database server:
     sqlcmd -S localhost -E -C -b -i enable_tde.sql ^
       -v DB=Politex CERT=Politex_TDE ^
          MASTER_KEY_PASSWORD="<long password 1>" ^
          CERT_BACKUP_PASSWORD="<long password 2>" ^
          CERT_BACKUP_DIR="D:\PolitexKeys"

   IMPORTANT: the certificate backup (.cer + .pvk) and both passwords are
   the only way to restore the database on another server. Copy them off the
   machine, apart from the database backups (e.g. a sealed USB key in the
   office safe and the password manager). Safe to run twice.
   ===================================================================== */
SET NOCOUNT ON;
USE master;
GO

IF NOT EXISTS (SELECT 1 FROM sys.symmetric_keys WHERE name = '##MS_DatabaseMasterKey##')
  CREATE MASTER KEY ENCRYPTION BY PASSWORD = '$(MASTER_KEY_PASSWORD)';
GO

IF NOT EXISTS (SELECT 1 FROM sys.certificates WHERE name = '$(CERT)')
BEGIN
  CREATE CERTIFICATE [$(CERT)] WITH SUBJECT = 'Politex TDE and backup encryption', EXPIRY_DATE = '2036-12-31';
  -- Back it up at once: without this file the database cannot be restored anywhere else
  BACKUP CERTIFICATE [$(CERT)] TO FILE = '$(CERT_BACKUP_DIR)\$(CERT).cer'
    WITH PRIVATE KEY (FILE = '$(CERT_BACKUP_DIR)\$(CERT).pvk',
                      ENCRYPTION BY PASSWORD = '$(CERT_BACKUP_PASSWORD)');
END;
GO

USE [$(DB)];
GO
IF NOT EXISTS (SELECT 1 FROM sys.dm_database_encryption_keys WHERE database_id = DB_ID())
  CREATE DATABASE ENCRYPTION KEY WITH ALGORITHM = AES_256 ENCRYPTION BY SERVER CERTIFICATE [$(CERT)];
GO
USE master;
GO
IF (SELECT is_encrypted FROM sys.databases WHERE name = '$(DB)') = 0
  ALTER DATABASE [$(DB)] SET ENCRYPTION ON;
GO

-- encryption_state 3 = encrypted (2 = still encrypting in the background)
SELECT DB_NAME(database_id) AS [database], encryption_state, key_algorithm, key_length, percent_complete
FROM sys.dm_database_encryption_keys WHERE database_id = DB_ID('$(DB)');
GO
