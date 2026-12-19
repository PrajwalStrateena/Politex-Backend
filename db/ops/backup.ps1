<#
.SYNOPSIS
  Encrypted, checked backup of the Politex database, copied off the machine.

.DESCRIPTION
  1. BACKUP DATABASE ... WITH ENCRYPTION (AES-256, the TDE certificate), CHECKSUM, COMPRESSION.
  2. RESTORE VERIFYONLY: the file is readable and complete.
  3. Copies the .bak to -Destination (a NAS share, an external drive, or a synced cloud folder) and removes
     copies older than -KeepDays in both places.
  4. Copies the complaint attachments folder (storage\attachments) to -Destination\attachments.
  Writes a line to backup.log next to this script; exits with code 1 on any failure, so Task Scheduler
  shows the run as failed.

  The encryption key for citizen numbers (secrets\pii.key or PII_KEY) and the TDE certificate backup are NOT
  copied: keep them apart from the backups.

  Backup encryption needs SQL Server Standard or Enterprise (or Developer). On Express, use -NoEncryption and
  keep -Destination on an encrypted drive (BitLocker).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File backup.ps1 -Destination \\office-nas\politex-backups

.EXAMPLE
  Every night at 01:00, as a Windows scheduled task (run once, as an administrator):
  schtasks /Create /TN "Politex backup" /SC DAILY /ST 01:00 /RU SYSTEM /RL HIGHEST ^
    /TR "powershell -NoProfile -ExecutionPolicy Bypass -File C:\Politex\Politex-Backend\db\ops\backup.ps1 -Destination \\office-nas\politex-backups"
#>
param(
  [Parameter(Mandatory = $true)] [string] $Destination,
  [string] $Server = 'localhost',
  [string] $Database = 'Politex',
  [string] $Certificate = 'Politex_TDE',
  [int] $KeepDays = 30,
  [switch] $NoEncryption
)

$ErrorActionPreference = 'Stop'
$log = Join-Path $PSScriptRoot 'backup.log'
function Write-Log([string] $message) {
  $line = '{0:yyyy-MM-dd HH:mm:ss}  {1}' -f (Get-Date), $message
  Add-Content -Path $log -Value $line -Encoding utf8
  Write-Output $line
}

function Invoke-Sql([string] $sql) {
  # -b: stop and return an error code on the first SQL error
  $output = & sqlcmd -S $Server -E -C -b -h -1 -W -Q "SET NOCOUNT ON; $sql" 2>&1
  if ($LASTEXITCODE -ne 0) { throw "sqlcmd failed: $output" }
  return $output
}

try {
  if (-not (Test-Path $Destination)) { New-Item -ItemType Directory -Force -Path $Destination | Out-Null }
  # The SQL Server service writes the file into its own backup folder; it is copied from there
  $folder = (Invoke-Sql "SELECT CAST(SERVERPROPERTY('InstanceDefaultBackupPath') AS NVARCHAR(400))" | Select-Object -First 1).Trim()
  $name = '{0}_{1:yyyyMMdd_HHmm}.bak' -f $Database, (Get-Date)
  $file = Join-Path $folder $name

  $encryption = if ($NoEncryption) { '' } else { ", ENCRYPTION (ALGORITHM = AES_256, SERVER CERTIFICATE = [$Certificate])" }
  Invoke-Sql "BACKUP DATABASE [$Database] TO DISK = N'$file' WITH INIT, CHECKSUM, COMPRESSION$encryption" | Out-Null
  Invoke-Sql "RESTORE VERIFYONLY FROM DISK = N'$file' WITH CHECKSUM" | Out-Null
  Write-Log "backup ok: $file (verified$(if ($NoEncryption) { ', NOT encrypted' } else { ', encrypted' }))"

  Copy-Item -Path $file -Destination (Join-Path $Destination $name) -Force
  $attachments = Join-Path $PSScriptRoot '..\..\storage\attachments'
  if (Test-Path $attachments) {
    robocopy $attachments (Join-Path $Destination 'attachments') /MIR /R:2 /W:5 /NFL /NDL /NJH /NJS | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "copying attachments failed (robocopy $LASTEXITCODE)" }
  }
  Write-Log "copied to $Destination"

  $cutoff = (Get-Date).AddDays(-$KeepDays)
  foreach ($place in @($folder, $Destination)) {
    Get-ChildItem -Path $place -Filter "$($Database)_*.bak" -File |
      Where-Object { $_.LastWriteTime -lt $cutoff } |
      ForEach-Object { Remove-Item $_.FullName -Force; Write-Log "removed old backup $($_.FullName)" }
  }
  exit 0
}
catch {
  Write-Log "BACKUP FAILED: $($_.Exception.Message)"
  exit 1
}
