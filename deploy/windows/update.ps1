# Installs a new version of CertiWatch. Run as Administrator.
#
#   1. stops the CertiWatch tasks
#   2. copies the new code from -SourcePath over -InstallPath
#      (never touches backend\.env, frontend\.env*, the virtualenv,
#       node_modules or the data folder)
#   3. pip install -r requirements.txt, migrate, collectstatic
#   4. npm ci + npm run build
#   5. starts the tasks again
#   6. runs check_documents and checks http://127.0.0.1:8000/api/health
#
# Usage (new code unzipped to C:\CertiWatch-new):
#   powershell -ExecutionPolicy Bypass -File C:\CertiWatch-new\deploy\windows\update.ps1 -SourcePath C:\CertiWatch-new
# Tip: run backup.ps1 first.

param(
    [Parameter(Mandatory = $true)][string]$SourcePath,
    [string]$InstallPath = 'C:\CertiWatch',
    [string]$DataPath = 'C:\CertiWatchData'
)

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"

$log = Join-Path $DataPath 'logs\update.log'

function Invoke-CwStep {
    param([string]$Title, [scriptblock]$Command)
    Write-Host "==> $Title" -ForegroundColor Cyan
    Write-CwLog $log $Title
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Title failed (exit code $LASTEXITCODE)" }
}

$SourcePath = (Resolve-Path $SourcePath).Path
if (-not (Test-Path (Join-Path $SourcePath 'backend\manage.py'))) {
    throw "$SourcePath does not look like the CertiWatch code (backend\manage.py missing)."
}
if (-not (Test-Path (Join-Path $InstallPath 'backend\.env'))) {
    throw "$InstallPath\backend\.env not found. For a first install follow DEPLOYMENT.md instead."
}

Write-CwLog $log "=== update started from $SourcePath ==="

# 1. Stop everything.
foreach ($name in $CwTaskNames) {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    }
}
Stop-CwPortOwner 8000
Stop-CwPortOwner 3000
Start-Sleep -Seconds 2

# 2. Copy code. /MIR mirrors the source; excluded files/folders are left alone.
if ($SourcePath.TrimEnd('\') -ne $InstallPath.TrimEnd('\')) {
    Write-Host '==> Copying code' -ForegroundColor Cyan
    $excludeDirs = @(
        (Join-Path $InstallPath 'backend\.venv'),
        (Join-Path $InstallPath 'backend\data'),
        (Join-Path $InstallPath 'backend\media'),
        (Join-Path $InstallPath 'backend\staticfiles'),
        (Join-Path $InstallPath 'frontend\node_modules'),
        (Join-Path $InstallPath 'frontend\.next'),
        (Join-Path $SourcePath 'backend\.venv'),
        (Join-Path $SourcePath 'backend\data'),
        (Join-Path $SourcePath 'backend\media'),
        (Join-Path $SourcePath 'frontend\node_modules'),
        (Join-Path $SourcePath 'frontend\.next'),
        '.git', '__pycache__',
        $DataPath
    )
    & robocopy.exe $SourcePath $InstallPath /MIR /R:2 /W:2 /NFL /NDL /NP /XD @excludeDirs /XF .env .env.local
    if ($LASTEXITCODE -ge 8) { throw "Copying the code failed (robocopy exit code $LASTEXITCODE)" }
    $global:LASTEXITCODE = 0
}

$backend = Join-Path $InstallPath 'backend'
$frontend = Join-Path $InstallPath 'frontend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$env:CERTIWATCH_DATA_DIR = $DataPath

# 3. Backend
if (-not (Test-Path $python)) {
    Invoke-CwStep 'Create Python virtual environment' { & py -3.11 -m venv (Join-Path $backend '.venv') }
}
Push-Location $backend
try {
    Invoke-CwStep 'pip install' { & $python -m pip install --disable-pip-version-check -r requirements.txt }
    Invoke-CwStep 'migrate' { & $python manage.py migrate --noinput }
    Invoke-CwStep 'collectstatic' { & $python manage.py collectstatic --noinput }
} finally {
    Pop-Location
}

# 4. Frontend
$npm = Get-CwNpm
Push-Location $frontend
try {
    Invoke-CwStep 'npm ci' { & $npm ci }
    Invoke-CwStep 'npm run build' { & $npm run build }
} finally {
    Pop-Location
}

# 5. Start again (reminders/backup keep their daily schedule).
foreach ($name in 'CertiWatch Backend', 'CertiWatch Website') {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { Start-ScheduledTask -TaskName $name }
}

# 6. Checks
Push-Location $backend
& $python manage.py check_documents
$docsCode = $LASTEXITCODE
Pop-Location

Write-Host '==> Waiting for /api/health' -ForegroundColor Cyan
$health = $null
for ($i = 0; $i -lt 30 -and -not $health; $i++) {
    Start-Sleep -Seconds 3
    try { $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/health' -TimeoutSec 5 } catch { }
}
if ($health -and $health.status -eq 'ok') {
    Write-Host "Health OK (database=$($health.database), media_writable=$($health.media_writable), time=$($health.time))" -ForegroundColor Green
    Write-CwLog $log '=== update finished: health OK ==='
} else {
    Write-Host 'Health check FAILED - see logs\backend.log and logs\app.log.' -ForegroundColor Red
    Write-CwLog $log '=== update finished: health check FAILED ==='
    exit 1
}
if ($docsCode -ne 0) {
    Write-Host 'Some document files are missing (listed above).' -ForegroundColor Yellow
}
