# Runs the daily reminder check once: refreshes certificate statuses, sends
# due alert emails and updates in-app notifications.
# The "CertiWatch Reminders" scheduled task runs it every day at 08:00 and
# 3 minutes after the PC starts (a second run on the same day sends nothing
# new). Overlapping runs are prevented inside check_reminders.
#
# Output is appended to <DataPath>\logs\reminders.log. Exits with the
# command's exit code.
#
# Usage: powershell -ExecutionPolicy Bypass -File run-reminders.ps1 [-InstallPath C:\CertiWatch] [-DataPath C:\CertiWatchData]

param(
    [string]$InstallPath = 'C:\CertiWatch',
    [string]$DataPath = 'C:\CertiWatchData'
)

. "$PSScriptRoot\common.ps1"

$backend = Join-Path $InstallPath 'backend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$log = Join-Path $DataPath 'logs\reminders.log'

Write-CwLog $log '=== check_reminders started ==='
if (-not (Test-Path $python)) {
    Write-CwLog $log "ERROR: Python not found at $python"
    exit 1
}

Set-Location $backend
$env:CERTIWATCH_DATA_DIR = $DataPath
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONIOENCODING = 'utf-8'

# Read the command's UTF-8 output correctly (Arabic names). May fail when
# there is no console (hidden task); the output is still captured then.
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$output = & cmd.exe /c "`"$python`" manage.py check_reminders 2>&1"
$code = $LASTEXITCODE
foreach ($line in $output) { Write-CwLog $log "$line" }
Write-CwLog $log "=== check_reminders finished (exit code $code) ==="
exit $code
