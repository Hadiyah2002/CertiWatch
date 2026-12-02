# Starts the CertiWatch website (Next.js production server) on 127.0.0.1:3000.
# Open it in a browser at http://localhost:3000. Requires a build first
# (npm ci + npm run build, done by update.ps1 / DEPLOYMENT.md).
# The "CertiWatch Website" scheduled task starts it at boot and restarts it
# (every 1 minute) if it ever stops.
#
# Output goes to <DataPath>\logs\website.log.
#
# Usage: powershell -ExecutionPolicy Bypass -File start-frontend.ps1 [-InstallPath C:\CertiWatch] [-DataPath C:\CertiWatchData]

param(
    [string]$InstallPath = 'C:\CertiWatch',
    [string]$DataPath = 'C:\CertiWatchData'
)

. "$PSScriptRoot\common.ps1"

$frontend = Join-Path $InstallPath 'frontend'
$log = Join-Path $DataPath 'logs\website.log'

Limit-CwLogSize -LogFile $log
if (-not (Test-Path (Join-Path $frontend '.next\BUILD_ID'))) {
    Write-CwLog $log "ERROR: no production build in $frontend\.next. Run 'npm ci' and 'npm run build' there first."
    exit 1
}

try {
    $npm = Get-CwNpm
} catch {
    Write-CwLog $log "ERROR: $($_.Exception.Message)"
    exit 1
}

Set-Location $frontend
$env:NODE_ENV = 'production'

Write-CwLog $log 'Starting website (next start) on 127.0.0.1:3000'
& cmd.exe /c "`"$npm`" run start -- -H 127.0.0.1 -p 3000 >> `"$log`" 2>&1"
$code = $LASTEXITCODE
Write-CwLog $log "Website stopped (exit code $code)"

# Should never stop on its own: report failure so Task Scheduler restarts it.
if ($code -eq 0) { $code = 1 }
exit $code
