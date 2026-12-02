# Restores CertiWatch from a backup made by backup.ps1. THIS REPLACES the
# current database. Asks for confirmation first.
#
# Steps: choose a dump (daily or monthly) -> stop the CertiWatch tasks ->
# pg_restore --clean -> copy documents back from backups\documents into
# <DataPath>\media (files already there are kept) -> start the tasks ->
# check_documents.
#
# Usage (as Administrator):
#   powershell -ExecutionPolicy Bypass -File restore.ps1                 (shows a numbered list to choose from)
#   powershell -ExecutionPolicy Bypass -File restore.ps1 -DumpFile C:\CertiWatchData\backups\db\daily\certiwatch_2026-11-20.dump
#   add -SkipDocuments to restore only the database.

param(
    [string]$DumpFile = '',
    [switch]$SkipDocuments,
    [string]$InstallPath = 'C:\CertiWatch',
    [string]$DataPath = 'C:\CertiWatchData',
    [string]$PgBin = ''
)

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"

$log = Join-Path $DataPath 'logs\restore.log'
$backupRoot = Join-Path $DataPath 'backups'
$documentsDir = Join-Path $backupRoot 'documents'
$mediaDir = Join-Path $DataPath 'media'

# 1. Choose the dump
if (-not $DumpFile) {
    $dumps = @()
    $dumps += Get-ChildItem (Join-Path $backupRoot 'db\daily') -Filter '*.dump' -File -ErrorAction SilentlyContinue
    $dumps += Get-ChildItem (Join-Path $backupRoot 'db\monthly') -Filter '*.dump' -File -ErrorAction SilentlyContinue
    $dumps += Get-ChildItem (Join-Path $backupRoot 'db') -Filter '*.dump' -File -ErrorAction SilentlyContinue
    $dumps = @($dumps | Sort-Object LastWriteTime -Descending | Select-Object -First 30)
    if ($dumps.Count -eq 0) { throw "No backups found in $backupRoot\db. Pass -DumpFile <path>." }
    Write-Host ''
    Write-Host 'Available backups (newest first):'
    for ($i = 0; $i -lt $dumps.Count; $i++) {
        $kind = Split-Path -Leaf (Split-Path -Parent $dumps[$i].FullName)
        Write-Host ("  [{0,2}] {1,-30} {2,-8} {3:dd/MM/yyyy HH:mm}" -f ($i + 1), $dumps[$i].Name, $kind, $dumps[$i].LastWriteTime)
    }
    $choice = Read-Host 'Type the number of the backup to restore'
    $index = 0
    if (-not [int]::TryParse($choice, [ref]$index) -or $index -lt 1 -or $index -gt $dumps.Count) {
        Write-Host 'No valid choice. Nothing was changed.'
        exit 1
    }
    $DumpFile = $dumps[$index - 1].FullName
}
if (-not (Test-Path $DumpFile)) { throw "Dump file not found: $DumpFile" }

$envValues = Read-CwEnvFile (Join-Path $InstallPath 'backend\.env')
$dbName = if ($envValues['DB_NAME']) { $envValues['DB_NAME'] } else { 'certiwatch' }
$dbUser = if ($envValues['DB_USER']) { $envValues['DB_USER'] } else { 'certiwatch' }
$dbHost = if ($envValues['DB_HOST']) { $envValues['DB_HOST'] } else { 'localhost' }
$dbPort = if ($envValues['DB_PORT']) { $envValues['DB_PORT'] } else { '5432' }

# 2. Big confirmation
Write-Host ''
Write-Host '#############################################################' -ForegroundColor Red
Write-Host '#                  CertiWatch  RESTORE                      #' -ForegroundColor Red
Write-Host '#############################################################' -ForegroundColor Red
Write-Host "The database '$dbName' will be REPLACED with:" -ForegroundColor Yellow
Write-Host "    $DumpFile" -ForegroundColor Yellow
if ($SkipDocuments) {
    Write-Host 'Documents: not touched (-SkipDocuments).'
} else {
    Write-Host "Documents: missing files are copied back from $documentsDir"
}
Write-Host 'Everything entered in CertiWatch since that backup will be LOST.' -ForegroundColor Red
Write-Host 'Tip: run backup.ps1 first, so you can go back if needed.'
Write-Host ''
$answer = Read-Host 'Are you sure? Type YES (capital letters) to continue'
if ($answer -cne 'YES') {
    Write-Host 'Cancelled. Nothing was changed.'
    exit 1
}

Write-CwLog $log "=== restore started from $DumpFile ==="

# 3. Stop the app so nothing writes while restoring.
foreach ($name in 'CertiWatch Backend', 'CertiWatch Website', 'CertiWatch Reminders') {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    }
}
Stop-CwPortOwner 8000
Stop-CwPortOwner 3000

# 4. Database
$pgRestore = Join-Path (Get-CwPgBin $PgBin) 'pg_restore.exe'
$env:PGPASSWORD = $envValues['DB_PASSWORD']
try {
    & $pgRestore --clean --if-exists --no-owner --no-privileges --no-password `
        --host=$dbHost --port=$dbPort --username=$dbUser --dbname=$dbName $DumpFile
    if ($LASTEXITCODE -ne 0) { throw "pg_restore failed with exit code $LASTEXITCODE" }
} finally {
    Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
}
Write-CwLog $log 'Database restored.'

# 5. Documents (copy back what is missing; never deletes anything)
if (-not $SkipDocuments) {
    if (Test-Path $documentsDir) {
        New-Item -ItemType Directory -Force -Path $mediaDir | Out-Null
        & robocopy.exe $documentsDir $mediaDir /E /XC /XN /XO /R:2 /W:2 /NFL /NDL /NP /NJH /NJS | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "robocopy of documents failed with exit code $LASTEXITCODE" }
        Write-CwLog $log "Documents copied back from $documentsDir"
    } else {
        Write-Host "No documents backup at $documentsDir - documents not restored." -ForegroundColor Yellow
    }
}

# 6. Start again
foreach ($name in 'CertiWatch Backend', 'CertiWatch Website') {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { Start-ScheduledTask -TaskName $name }
}

# 7. Report documents the database mentions but that are not on disk.
$python = Join-Path $InstallPath 'backend\.venv\Scripts\python.exe'
Push-Location (Join-Path $InstallPath 'backend')
$env:CERTIWATCH_DATA_DIR = $DataPath
& $python manage.py check_documents
$docsCode = $LASTEXITCODE
Pop-Location

Write-CwLog $log "=== restore finished (check_documents exit code $docsCode) ==="
Write-Host 'Restore finished. Open http://localhost:3000/login to check.' -ForegroundColor Green
