# Run ONCE as Administrator after installing CertiWatch (see DEPLOYMENT.md).
# Creates four Windows Task Scheduler tasks, all running as SYSTEM with no
# visible window (they run whether or not anyone is logged in):
#
#   CertiWatch Backend    at startup; restarts every 1 minute if it stops; no time limit
#   CertiWatch Website    at startup; restarts every 1 minute if it stops; no time limit
#   CertiWatch Reminders  daily at 08:00 (PC local time = Saudi time), repeating
#                         every 2 hours until 20:00, plus 3 minutes after startup;
#                         runs as soon as possible after a missed start. Extra runs
#                         are harmless: a run only sends what is due and not yet sent.
#   CertiWatch Backup     daily 23:00 and 10 minutes after startup; runs as soon as possible after a missed start
#
# Also creates a "CertiWatch" desktop shortcut (all users) to http://localhost:3000/login.
# No firewall rules are added: everything listens on 127.0.0.1 only.
# Running it again simply updates the tasks. Remove them with uninstall-tasks.ps1.
#
# Usage: powershell -ExecutionPolicy Bypass -File install-tasks.ps1 [-InstallPath C:\CertiWatch] [-DataPath C:\CertiWatchData]

param(
    [string]$InstallPath = 'C:\CertiWatch',
    [string]$DataPath = 'C:\CertiWatchData'
)

$ErrorActionPreference = 'Stop'

$identity = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Please run this script as Administrator (right-click PowerShell > Run as administrator).'
}

$scripts = Join-Path $InstallPath 'deploy\windows'
foreach ($name in 'start-backend.ps1', 'start-frontend.ps1', 'run-reminders.ps1', 'backup.ps1') {
    if (-not (Test-Path (Join-Path $scripts $name))) { throw "Missing script: $scripts\$name" }
}
New-Item -ItemType Directory -Force -Path (Join-Path $DataPath 'logs') | Out-Null

function New-CwAction([string]$Script) {
    $arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass " +
        "-File `"$scripts\$Script`" -InstallPath `"$InstallPath`" -DataPath `"$DataPath`""
    New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments -WorkingDirectory $scripts
}

$principal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\SYSTEM' -LogonType ServiceAccount -RunLevel Highest

# Long-running servers: no time limit, restart every minute on failure.
$serverSettings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew

# Daily jobs: catch up after a missed start (PC was off at 08:00 / 23:00).
$jobSettings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
    -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew

$startup = New-ScheduledTaskTrigger -AtStartup
$reminderStartup = New-ScheduledTaskTrigger -AtStartup
$reminderStartup.Delay = 'PT3M'   # 3 minutes after boot, once backend/DB are up
# Backup also 10 minutes after boot: a PC that is switched off every evening
# never reaches 23:00, so it is backed up each morning instead.
$backupStartup = New-ScheduledTaskTrigger -AtStartup
$backupStartup.Delay = 'PT10M'

# Daily at 08:00, then every 2 hours for 12 hours (08:00, 10:00 ... 20:00), so a
# failed send (e.g. no internet at 08:00) is retried the same day.
$reminderDaily = New-ScheduledTaskTrigger -Daily -At '08:00'
$reminderDaily.Repetition = (New-ScheduledTaskTrigger -Once -At '08:00' `
    -RepetitionInterval (New-TimeSpan -Hours 2) -RepetitionDuration (New-TimeSpan -Hours 12)).Repetition

$tasks = @(
    @{ Name = 'CertiWatch Backend';   Script = 'start-backend.ps1';  Triggers = @($startup); Settings = $serverSettings;
       Description = 'CertiWatch backend (Django/waitress) on 127.0.0.1:8000.' },
    @{ Name = 'CertiWatch Website';   Script = 'start-frontend.ps1'; Triggers = @($startup); Settings = $serverSettings;
       Description = 'CertiWatch website (Next.js) on 127.0.0.1:3000.' },
    @{ Name = 'CertiWatch Reminders'; Script = 'run-reminders.ps1';
       Triggers = @($reminderDaily, $reminderStartup); Settings = $jobSettings;
       Description = 'CertiWatch reminder emails and notifications (08:00-20:00 every 2 hours, and after startup).' },
    @{ Name = 'CertiWatch Backup';    Script = 'backup.ps1';
       Triggers = @((New-ScheduledTaskTrigger -Daily -At '23:00'), $backupStartup); Settings = $jobSettings;
       Description = 'CertiWatch daily database + documents backup (23:00, and 10 minutes after startup).' }
)

foreach ($task in $tasks) {
    Register-ScheduledTask -TaskName $task.Name -Description $task.Description `
        -Action (New-CwAction $task.Script) -Trigger $task.Triggers -Settings $task.Settings `
        -Principal $principal -Force | Out-Null
    Write-Host "Registered task: $($task.Name)" -ForegroundColor Green
}

# Start the servers now so there is no need to reboot right away.
Start-ScheduledTask -TaskName 'CertiWatch Backend'
Start-ScheduledTask -TaskName 'CertiWatch Website'

# Desktop shortcut for every user of this PC (opens the login page, which
# goes straight to the Dashboard when already logged in).
$publicDesktop = [Environment]::GetFolderPath('CommonDesktopDirectory')
$shortcut = Join-Path $publicDesktop 'CertiWatch.url'
$icon = Join-Path $scripts 'certiwatch.ico'
$lines = @('[InternetShortcut]', 'URL=http://localhost:3000/login')
if (Test-Path $icon) { $lines += @("IconFile=$icon", 'IconIndex=0') }
Set-Content -Path $shortcut -Encoding ASCII -Value $lines
Write-Host "Desktop shortcut created: $shortcut" -ForegroundColor Green

Write-Host ''
Write-Host 'Done. Backend and website are starting (give them about a minute).'
Write-Host 'Open http://localhost:3000/login, then restart the PC once to confirm everything starts by itself.'
