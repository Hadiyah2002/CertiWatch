# Nightly backup of CertiWatch (the "CertiWatch Backup" task runs it at 23:00;
# nobody needs to do anything).
#
#   <DataPath>\backups\db\daily\certiwatch_YYYY-MM-DD.dump   pg_dump custom format, kept 30 days
#   <DataPath>\backups\db\monthly\certiwatch_YYYY-MM.dump    first backup of each month, kept 12 months
#   <DataPath>\backups\documents\                            copy of <DataPath>\media. Only NEW files
#                                                            are copied; nothing is ever deleted here.
#
# Optional second copy: set CERTIWATCH_BACKUP_COPY_TO in backend\.env (e.g.
# E:\CertiWatchBackup on a USB drive). The same folders are copied there. If the
# drive is missing, a warning is logged and the local backup still counts as OK.
#
# The database password is read from backend\.env and given to pg_dump via
# PGPASSWORD for this process only (it is removed again at the end).
# Results: <DataPath>\logs\backup.log and <DataPath>\status\backup_last_run.json
# (shown on the Dashboard "Alert system" card).
#
# Usage: powershell -ExecutionPolicy Bypass -File backup.ps1 [-InstallPath C:\CertiWatch] [-DataPath C:\CertiWatchData] [-PgBin "C:\Program Files\PostgreSQL\16\bin"]

param(
    [string]$InstallPath = 'C:\CertiWatch',
    [string]$DataPath = 'C:\CertiWatchData',
    [int]$KeepDays = 30,
    [int]$KeepMonths = 12,
    [string]$PgBin = ''
)

. "$PSScriptRoot\common.ps1"

$log = Join-Path $DataPath 'logs\backup.log'
$statusFile = Join-Path $DataPath 'status\backup_last_run.json'
$backupRoot = Join-Path $DataPath 'backups'
$dailyDir = Join-Path $backupRoot 'db\daily'
$monthlyDir = Join-Path $backupRoot 'db\monthly'
$documentsDir = Join-Path $backupRoot 'documents'
$mediaDir = Join-Path $DataPath 'media'
$today = Get-Date -Format 'yyyy-MM-dd'
$thisMonth = Get-Date -Format 'yyyy-MM'

$result = [ordered]@{
    run_at       = ''
    ok           = $false
    daily_file   = $null
    monthly_file = $null
    copy_to      = $null
    copy_ok      = $null
    warnings     = @()
    error        = $null
}

# Copy only files that are not in the destination yet (never overwrite, never delete).
function Copy-CwNewFiles([string]$From, [string]$To) {
    & robocopy.exe $From $To /E /XC /XN /XO /R:2 /W:2 /NFL /NDL /NP /NJH /NJS | Out-Null
    # robocopy: exit codes 0-7 mean success, 8+ mean failure.
    if ($LASTEXITCODE -ge 8) { throw "robocopy $From -> $To failed with exit code $LASTEXITCODE" }
    $global:LASTEXITCODE = 0
}

try {
    Write-CwLog $log '=== backup started ==='
    New-Item -ItemType Directory -Force -Path $dailyDir, $monthlyDir, $documentsDir | Out-Null

    $envValues = Read-CwEnvFile (Join-Path $InstallPath 'backend\.env')
    $dbName = if ($envValues['DB_NAME']) { $envValues['DB_NAME'] } else { 'certiwatch' }
    $dbUser = if ($envValues['DB_USER']) { $envValues['DB_USER'] } else { 'certiwatch' }
    $dbHost = if ($envValues['DB_HOST']) { $envValues['DB_HOST'] } else { 'localhost' }
    $dbPort = if ($envValues['DB_PORT']) { $envValues['DB_PORT'] } else { '5432' }
    $copyTo = $envValues['CERTIWATCH_BACKUP_COPY_TO']

    # 1. Database -> daily dump
    $pgDump = Join-Path (Get-CwPgBin $PgBin) 'pg_dump.exe'
    $dailyFile = Join-Path $dailyDir "certiwatch_$today.dump"
    $env:PGPASSWORD = $envValues['DB_PASSWORD']
    try {
        # Right after startup the database may not accept connections yet:
        # try up to 5 times, 1 minute apart.
        for ($attempt = 1; $attempt -le 5; $attempt++) {
            & $pgDump --format=custom --no-password --host=$dbHost --port=$dbPort --username=$dbUser --file=$dailyFile $dbName
            if ($LASTEXITCODE -eq 0) { break }
            if ($attempt -eq 5) { throw "pg_dump failed with exit code $LASTEXITCODE (5 attempts)" }
            Write-CwLog $log "pg_dump failed with exit code $LASTEXITCODE (attempt $attempt of 5), retrying in 60 seconds"
            Start-Sleep -Seconds 60
        }
    } finally {
        Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
    }
    $sizeMb = [math]::Round((Get-Item $dailyFile).Length / 1MB, 2)
    $result.daily_file = $dailyFile
    Write-CwLog $log "Database saved to $dailyFile ($sizeMb MB)"

    # 2. First backup of a new month -> monthly copy
    $monthlyFile = Join-Path $monthlyDir "certiwatch_$thisMonth.dump"
    if (-not (Test-Path $monthlyFile)) {
        Copy-Item $dailyFile $monthlyFile
        Write-CwLog $log "Monthly copy saved to $monthlyFile"
    }
    $result.monthly_file = $monthlyFile

    # 3. Documents: add new files only
    if (Test-Path $mediaDir) {
        Copy-CwNewFiles $mediaDir $documentsDir
        Write-CwLog $log "New documents copied to $documentsDir"
    } else {
        Write-CwLog $log "No media folder at $mediaDir (no documents uploaded yet) - skipped."
    }

    # 4. Retention (by the date in the file name)
    $dayCutoff = (Get-Date).Date.AddDays(-$KeepDays)
    foreach ($item in Get-ChildItem $dailyDir -Filter 'certiwatch_*.dump' -File -ErrorAction SilentlyContinue) {
        if ($item.Name -match '(\d{4}-\d{2}-\d{2})') {
            if ([datetime]::ParseExact($Matches[1], 'yyyy-MM-dd', $null) -lt $dayCutoff) {
                Remove-Item -Force $item.FullName
                Write-CwLog $log "Deleted old daily backup $($item.Name)"
            }
        }
    }
    $monthCutoff = (Get-Date -Day 1).Date.AddMonths(-$KeepMonths)
    foreach ($item in Get-ChildItem $monthlyDir -Filter 'certiwatch_*.dump' -File -ErrorAction SilentlyContinue) {
        if ($item.Name -match '(\d{4}-\d{2})\.dump$') {
            if ([datetime]::ParseExact($Matches[1], 'yyyy-MM', $null) -lt $monthCutoff) {
                Remove-Item -Force $item.FullName
                Write-CwLog $log "Deleted old monthly backup $($item.Name)"
            }
        }
    }

    $result.ok = $true

    # 5. Optional second copy (e.g. USB drive). Problems here are warnings only.
    if ($copyTo) {
        $result.copy_to = $copyTo
        $root = [System.IO.Path]::GetPathRoot($copyTo)
        if (-not $root -or -not (Test-Path $root)) {
            $warning = "Second backup copy skipped: drive $root for $copyTo is not connected."
            $result.warnings += $warning
            $result.copy_ok = $false
            Write-CwLog $log "WARNING: $warning"
        } else {
            try {
                New-Item -ItemType Directory -Force -Path $copyTo | Out-Null
                # Database folder mirrored (same 30-day / 12-month retention as here).
                & robocopy.exe (Join-Path $backupRoot 'db') (Join-Path $copyTo 'db') /MIR /R:2 /W:2 /NFL /NDL /NP /NJH /NJS | Out-Null
                if ($LASTEXITCODE -ge 8) { throw "robocopy of the database backups failed with exit code $LASTEXITCODE" }
                $global:LASTEXITCODE = 0
                Copy-CwNewFiles $documentsDir (Join-Path $copyTo 'documents')
                $result.copy_ok = $true
                Write-CwLog $log "Second copy updated in $copyTo"
            } catch {
                $warning = "Second backup copy to $copyTo failed: $($_.Exception.Message)"
                $result.warnings += $warning
                $result.copy_ok = $false
                Write-CwLog $log "WARNING: $warning"
            }
        }
    }

    Write-CwLog $log '=== backup finished OK ==='
} catch {
    $result.error = $_.Exception.Message
    Write-CwLog $log "ERROR: $($_.Exception.Message)"
    Write-CwLog $log '=== backup FAILED ==='
}

# Status file for the Dashboard (UTF-8 without BOM).
try {
    $result.run_at = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz')
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $statusFile) | Out-Null
    $json = $result | ConvertTo-Json -Depth 4
    [System.IO.File]::WriteAllText($statusFile, $json, (New-Object System.Text.UTF8Encoding($false)))
} catch {
    Write-CwLog $log "WARNING: could not write $statusFile : $($_.Exception.Message)"
}

if ($result.ok) { exit 0 } else { exit 1 }
