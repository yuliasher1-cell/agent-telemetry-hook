# Stops everything started by start.ps1. Data stays in windows\data.
$PidFile = Join-Path $PSScriptRoot "pids.txt"
if (-not (Test-Path $PidFile)) { Write-Host "Nothing to stop."; exit 0 }
foreach ($line in Get-Content $PidFile) {
    $name, $procId = $line -split "=", 2
    try {
        Stop-Process -Id ([int]$procId) -Force -ErrorAction Stop
        Write-Host "[stop] $name (pid $procId)"
    } catch {
        Write-Host "[--]   $name was not running"
    }
}
Remove-Item $PidFile
