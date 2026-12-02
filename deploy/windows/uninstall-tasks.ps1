# Run as Administrator. Stops and removes the four CertiWatch scheduled tasks
# and the desktop shortcut. Does NOT touch the code, .env, the database or
# the data folder (documents, logs, backups).
#
# Usage: powershell -ExecutionPolicy Bypass -File uninstall-tasks.ps1

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"

$identity = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Please run this script as Administrator.'
}

foreach ($name in $CwTaskNames) {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "Removed task: $name"
    }
}
# Make sure nothing keeps running on the CertiWatch ports.
Stop-CwPortOwner 8000
Stop-CwPortOwner 3000

$shortcut = Join-Path ([Environment]::GetFolderPath('CommonDesktopDirectory')) 'CertiWatch.url'
if (Test-Path $shortcut) {
    Remove-Item $shortcut
    Write-Host "Removed shortcut: $shortcut"
}
Write-Host 'Done.'
