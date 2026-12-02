# Shared helpers for the CertiWatch Windows scripts. Dot-source it:
#   . "$PSScriptRoot\common.ps1"
# (Keep this file plain ASCII: Windows PowerShell 5.1 misreads UTF-8 without BOM.)

# Append one timestamped line to a log file (creates the folder if needed).
function Write-CwLog {
    param([string]$LogFile, [string]$Message)
    $dir = Split-Path -Parent $LogFile
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Add-Content -Path $LogFile -Value "[$stamp] $Message" -Encoding UTF8
}

# Keep long-running logs (backend.log, website.log) from growing forever:
# if the file is larger than MaxMB, rename it to <name>.1 (replacing the old .1).
function Limit-CwLogSize {
    param([string]$LogFile, [int]$MaxMB = 10)
    if ((Test-Path $LogFile) -and ((Get-Item $LogFile).Length -gt ($MaxMB * 1MB))) {
        Move-Item -Force $LogFile "$LogFile.1"
    }
}

# Read KEY=VALUE pairs from a .env file into a hashtable (comments ignored).
function Read-CwEnvFile {
    param([string]$Path)
    $values = @{}
    if (-not (Test-Path $Path)) { return $values }
    foreach ($line in Get-Content -Path $Path -Encoding UTF8) {
        $trimmed = $line.Trim()
        if ($trimmed -eq '' -or $trimmed.StartsWith('#')) { continue }
        $eq = $trimmed.IndexOf('=')
        if ($eq -lt 1) { continue }
        $key = $trimmed.Substring(0, $eq).Trim()
        $value = $trimmed.Substring($eq + 1).Trim()
        if (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'"))) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        $values[$key] = $value
    }
    return $values
}

# Full path to npm.cmd (SYSTEM tasks may not have the user's PATH).
function Get-CwNpm {
    $cmd = Get-Command npm.cmd -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $default = Join-Path $env:ProgramFiles 'nodejs\npm.cmd'
    if (Test-Path $default) { return $default }
    throw 'npm.cmd not found. Install Node.js 20 LTS (it adds itself to the system PATH).'
}

# Folder containing pg_dump.exe / pg_restore.exe (newest installed PostgreSQL).
function Get-CwPgBin {
    param([string]$PgBin = '')
    if ($PgBin -and (Test-Path (Join-Path $PgBin 'pg_dump.exe'))) { return $PgBin }
    $cmd = Get-Command pg_dump.exe -ErrorAction SilentlyContinue
    if ($cmd) { return (Split-Path -Parent $cmd.Source) }
    $root = Join-Path $env:ProgramFiles 'PostgreSQL'
    if (Test-Path $root) {
        $candidates = Get-ChildItem $root -Directory |
            Where-Object { Test-Path (Join-Path $_.FullName 'bin\pg_dump.exe') } |
            Sort-Object { [int]($_.Name -replace '[^0-9]', '') } -Descending
        if ($candidates) { return (Join-Path $candidates[0].FullName 'bin') }
    }
    throw 'pg_dump.exe not found. Install PostgreSQL or pass -PgBin "C:\Program Files\PostgreSQL\16\bin".'
}

# Stop whatever process is listening on a local TCP port (used by update.ps1
# so a stopped task never leaves python/node running on 8000/3000).
function Stop-CwPortOwner {
    param([int]$Port)
    $connections = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    foreach ($procId in ($connections | Select-Object -ExpandProperty OwningProcess -Unique)) {
        if ($procId -gt 0) { Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue }
    }
}

$CwTaskNames = @('CertiWatch Backend', 'CertiWatch Website', 'CertiWatch Reminders', 'CertiWatch Backup')
