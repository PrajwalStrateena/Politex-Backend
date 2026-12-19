<#
.SYNOPSIS
  Proves a backup can be restored: restores it under another name, checks it, then removes the copy.

.DESCRIPTION
  Restores the newest Politex_*.bak in -BackupFolder (or -File) as Politex_restore_test, runs DBCC CHECKDB,
  compares row counts of the main tables with the live database, and drops the copy. Run it once a month and
  after any change to the backup set-up; the result goes to backup.log.

  On another server, first restore the TDE certificate from its .cer/.pvk backup (see enable_tde.sql), or the
  restore fails: that is the encryption working.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File test_restore.ps1 -BackupFolder \\office-nas\politex-backups
#>
param(
  [string] $BackupFolder,
  [string] $File,
  [string] $Server = 'localhost',
  [string] $Database = 'Politex',
  [string] $TestName = 'Politex_restore_test'
)

$ErrorActionPreference = 'Stop'
$log = Join-Path $PSScriptRoot 'backup.log'
function Write-Log([string] $message) {
  $line = '{0:yyyy-MM-dd HH:mm:ss}  {1}' -f (Get-Date), $message
  Add-Content -Path $log -Value $line -Encoding utf8
  Write-Output $line
}
function Invoke-Sql([string] $sql) {
  $output = & sqlcmd -S $Server -E -C -b -h -1 -W -Q "SET NOCOUNT ON; $sql" 2>&1
  if ($LASTEXITCODE -ne 0) { throw "sqlcmd failed: $output" }
  return $output
}

try {
  if (-not $File) {
    $File = (Get-ChildItem -Path $BackupFolder -Filter "$($Database)_*.bak" -File |
             Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
  }
  if (-not $File) { throw "no $($Database)_*.bak found" }
  # The SQL Server service must be able to read the file: restore from its own backup folder
  $folder = (Invoke-Sql "SELECT CAST(SERVERPROPERTY('InstanceDefaultBackupPath') AS NVARCHAR(400))" | Select-Object -First 1).Trim()
  $local = Join-Path $folder ('restore_test_' + (Split-Path $File -Leaf))
  Copy-Item $File $local -Force
  $data = (Invoke-Sql "SELECT CAST(SERVERPROPERTY('InstanceDefaultDataPath') AS NVARCHAR(400))" | Select-Object -First 1).Trim()
  $logical = & sqlcmd -S $Server -E -C -h -1 -W -s '|' -Q "SET NOCOUNT ON; RESTORE FILELISTONLY FROM DISK = N'$local'"
  $moves = @()
  foreach ($row in $logical) {
    $parts = $row -split '\|'
    if ($parts.Count -gt 2 -and $parts[2] -in @('D', 'L')) {
      $ext = if ($parts[2] -eq 'L') { '_log.ldf' } else { '.mdf' }
      $moves += "MOVE N'$($parts[0])' TO N'$(Join-Path $data ($TestName + $ext))'"
    }
  }
  Invoke-Sql "IF DB_ID('$TestName') IS NOT NULL DROP DATABASE [$TestName]" | Out-Null
  Invoke-Sql "RESTORE DATABASE [$TestName] FROM DISK = N'$local' WITH $($moves -join ', '), RECOVERY, CHECKSUM" | Out-Null
  Invoke-Sql "DBCC CHECKDB ([$TestName]) WITH NO_INFOMSGS" | Out-Null
  $counts = Invoke-Sql @"
SELECT CONCAT('complaints ', (SELECT COUNT(*) FROM [$TestName].dbo.complaint), '/', (SELECT COUNT(*) FROM [$Database].dbo.complaint),
              ', events ', (SELECT COUNT(*) FROM [$TestName].dbo.complaint_event), '/', (SELECT COUNT(*) FROM [$Database].dbo.complaint_event),
              ', users ', (SELECT COUNT(*) FROM [$TestName].dbo.app_user), '/', (SELECT COUNT(*) FROM [$Database].dbo.app_user))
"@
  Invoke-Sql "DROP DATABASE [$TestName]" | Out-Null
  Remove-Item $local -Force
  Write-Log "restore test ok: $(Split-Path $File -Leaf) restored, CHECKDB clean; restored/live $counts"
  exit 0
}
catch {
  Write-Log "RESTORE TEST FAILED: $($_.Exception.Message)"
  try { Invoke-Sql "IF DB_ID('$TestName') IS NOT NULL DROP DATABASE [$TestName]" | Out-Null } catch {}
  exit 1
}
