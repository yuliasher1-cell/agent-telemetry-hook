# Starts OTel Collector -> Prometheus -> Grafana in the background (no Docker).
#   powershell -ExecutionPolicy Bypass -File .\windows\start.ps1
# Logs: windows\logs\*.log    Stop: .\windows\stop.ps1
$ErrorActionPreference = "Stop"

$Win   = $PSScriptRoot
$Repo  = Split-Path $Win -Parent
$Tools = Join-Path $Win "tools"
$Data  = Join-Path $Win "data"
$Logs  = Join-Path $Win "logs"
$PidFile = Join-Path $Win "pids.txt"
# Grafana does not create its data folder itself ("cannot find the path specified")
New-Item -ItemType Directory -Force -Path $Data, $Logs, (Join-Path $Data "grafana"), (Join-Path $Data "prometheus") | Out-Null

if (Test-Path $PidFile) {
    Write-Host "Already running? Run .\windows\stop.ps1 first." -ForegroundColor Yellow
    exit 1
}

function Find-Exe($Pattern) {
    $exe = Get-ChildItem -Path $Tools -Recurse -Filter $Pattern -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $exe) { throw "$Pattern not found in $Tools - run .\windows\setup.ps1 first" }
    return $exe.FullName
}

$otel = Find-Exe "otelcol-contrib.exe"
$prom = Find-Exe "prometheus.exe"
$grafanaHome = (Get-ChildItem $Tools -Directory -Filter "grafana*" | Select-Object -First 1).FullName
$grafanaExe = Join-Path $grafanaHome "bin\grafana.exe"
$grafanaArgs = @("server", "--homepath", "`"$grafanaHome`"")
if (-not (Test-Path $grafanaExe)) {           # older releases only ship grafana-server.exe
    $grafanaExe = Join-Path $grafanaHome "bin\grafana-server.exe"
    $grafanaArgs = @("--homepath", "`"$grafanaHome`"")
}

# Grafana is configured entirely through environment variables (inherited by the child process).
$env:AGENT_DASHBOARDS_DIR = Join-Path $Repo "observability\grafana\dashboards"
$env:GF_PATHS_PROVISIONING = Join-Path $Win "grafana\provisioning"
$env:GF_PATHS_DATA = Join-Path $Data "grafana"
$env:GF_PATHS_LOGS = $Logs
$env:GF_SERVER_HTTP_ADDR = "127.0.0.1"
$env:GF_SERVER_HTTP_PORT = "3000"
$env:GF_AUTH_ANONYMOUS_ENABLED = "true"
$env:GF_AUTH_ANONYMOUS_ORG_ROLE = "Viewer"
$env:GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH = Join-Path $env:AGENT_DASHBOARDS_DIR "agent-usage.json"

function Start-Bg($Name, $Exe, $ArgList) {
    $p = Start-Process -FilePath $Exe -ArgumentList $ArgList -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $Logs "$Name.out.log") `
        -RedirectStandardError  (Join-Path $Logs "$Name.log")
    Add-Content $PidFile "$Name=$($p.Id)"
    Write-Host "[run]  $Name (pid $($p.Id))"
}

Start-Bg "otel-collector" $otel @("--config=`"$(Join-Path $Win 'otel-collector.yaml')`"")
Start-Bg "prometheus" $prom @(
    "--config.file=`"$(Join-Path $Win 'prometheus.yml')`"",
    "--storage.tsdb.path=`"$(Join-Path $Data 'prometheus')`"",
    "--web.listen-address=127.0.0.1:9090")
Start-Bg "grafana" $grafanaExe $grafanaArgs

function Wait-Url($Name, $Url, $Seconds = 60) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2 | Out-Null
            Write-Host "[up]   $Name  $Url" -ForegroundColor Green
            return
        } catch { Start-Sleep -Milliseconds 700 }
    }
    Write-Host "[!!]   $Name did not answer at $Url - see windows\logs\$($Name).log" -ForegroundColor Red
}

Wait-Url "otel-collector" "http://127.0.0.1:8889/metrics"
Wait-Url "prometheus" "http://127.0.0.1:9090/-/ready"
Wait-Url "grafana" "http://127.0.0.1:3000/api/health" 120

Write-Host ""
Write-Host "Send data:  python -m demo.mock_agent --runs 60 --delay 0.5"
Write-Host "Dashboard:  http://localhost:3000   (login admin / admin)"
Start-Process "http://localhost:3000"
