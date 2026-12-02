# Starts the CertiWatch backend (Django) with waitress on 127.0.0.1:8000.
# Only this PC can reach it. Runs in the foreground until stopped; the
# "CertiWatch Backend" scheduled task starts it at boot and restarts it
# (every 1 minute) if it ever stops.
#
# Output goes to <DataPath>\logs\backend.log. App events (logins, uploads...)
# go to <DataPath>\logs\app.log.
#
# Usage: powershell -ExecutionPolicy Bypass -File start-backend.ps1 [-InstallPath C:\CertiWatch] [-DataPath C:\CertiWatchData]

param(
    [string]$InstallPath = 'C:\CertiWatch',
    [string]$DataPath = 'C:\CertiWatchData',
    [int]$Threads = 8
)

. "$PSScriptRoot\common.ps1"

$backend = Join-Path $InstallPath 'backend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$log = Join-Path $DataPath 'logs\backend.log'

Limit-CwLogSize -LogFile $log
if (-not (Test-Path $python)) {
    Write-CwLog $log "ERROR: Python virtual environment not found at $python (see DEPLOYMENT.md)."
    exit 1
}

Set-Location $backend
$env:CERTIWATCH_DATA_DIR = $DataPath
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONIOENCODING = 'utf-8'

Write-CwLog $log 'Starting backend (waitress) on 127.0.0.1:8000'
# cmd /c keeps stdout+stderr as plain text in the log file.
& cmd.exe /c "`"$python`" -m waitress --listen=127.0.0.1:8000 --threads=$Threads config.wsgi:application >> `"$log`" 2>&1"
$code = $LASTEXITCODE
Write-CwLog $log "Backend stopped (exit code $code)"

# The backend should never stop on its own. Report failure so Task
# Scheduler's "restart on failure" starts it again.
if ($code -eq 0) { $code = 1 }
exit $code
