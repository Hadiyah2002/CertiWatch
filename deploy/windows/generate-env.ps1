# Creates backend\.env from backend\.env.example, ONLY if .env does not exist
# yet (an existing .env is never overwritten). Fills in:
#   DJANGO_SECRET_KEY   random 64-character key
#   DJANGO_DEBUG        False
#   DJANGO_TIME_ZONE    Asia/Riyadh
#   CERTIWATCH_DATA_DIR the data folder (default C:\CertiWatchData)
# Afterwards, open backend\.env in Notepad and fill in DB_PASSWORD and the
# EMAIL_* values.
#
# Usage: powershell -ExecutionPolicy Bypass -File generate-env.ps1 [-InstallPath C:\CertiWatch] [-DataPath C:\CertiWatchData]

param(
    [string]$InstallPath = 'C:\CertiWatch',
    [string]$DataPath = 'C:\CertiWatchData'
)

$ErrorActionPreference = 'Stop'

$example = Join-Path $InstallPath 'backend\.env.example'
$target = Join-Path $InstallPath 'backend\.env'

if (Test-Path $target) {
    Write-Host "$target already exists - not changed." -ForegroundColor Yellow
    exit 0
}
if (-not (Test-Path $example)) { throw "Template not found: $example" }

# 64 random letters/digits from a cryptographic random generator.
$chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
$bytes = New-Object byte[] 64
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($bytes)
$rng.Dispose()
$secret = -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })

$replacements = [ordered]@{
    'DJANGO_SECRET_KEY'   = $secret
    'DJANGO_DEBUG'        = 'False'
    'DJANGO_TIME_ZONE'    = 'Asia/Riyadh'
    'CERTIWATCH_DATA_DIR' = $DataPath
}

$lines = Get-Content -Path $example -Encoding UTF8
$seen = @{}
$output = foreach ($line in $lines) {
    $match = [regex]::Match($line, '^\s*([A-Z0-9_]+)\s*=')
    if ($match.Success -and $replacements.Contains($match.Groups[1].Value)) {
        $key = $match.Groups[1].Value
        $seen[$key] = $true
        "$key=$($replacements[$key])"
    } else {
        $line
    }
}
foreach ($key in $replacements.Keys) {
    if (-not $seen.ContainsKey($key)) { $output += "$key=$($replacements[$key])" }
}

# UTF-8 without BOM (python-dotenv reads it cleanly).
[System.IO.File]::WriteAllLines($target, [string[]]$output, (New-Object System.Text.UTF8Encoding($false)))

New-Item -ItemType Directory -Force -Path $DataPath | Out-Null
Write-Host "Created $target with a new random DJANGO_SECRET_KEY." -ForegroundColor Green
Write-Host 'Next: open it in Notepad and fill in DB_PASSWORD and the EMAIL_* values.'
