# Downloads OTel Collector, Prometheus and Grafana (Windows builds) into windows\tools.
# Run once:  powershell -ExecutionPolicy Bypass -File .\windows\setup.ps1
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # Invoke-WebRequest is very slow with the progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$OtelVersion       = "0.114.0"
$PrometheusVersion = "2.55.1"
$GrafanaVersion    = "11.3.0"

$Tools = Join-Path $PSScriptRoot "tools"
$Downloads = Join-Path $Tools "_downloads"
New-Item -ItemType Directory -Force -Path $Tools, $Downloads | Out-Null

function Get-Tool($Name, $Url, $Archive, $Check) {
    if (Get-ChildItem -Path (Join-Path $Tools $Check) -ErrorAction SilentlyContinue) {
        Write-Host "[ok]   $Name already installed"
        return
    }
    $file = Join-Path $Downloads $Archive
    if (-not (Test-Path $file)) {
        Write-Host "[get]  $Name  <- $Url"
        Invoke-WebRequest -Uri $Url -OutFile $file -UseBasicParsing
    }
    Write-Host "[unz]  $Name"
    if ($Archive.EndsWith(".zip")) {
        Expand-Archive -Path $file -DestinationPath $Tools -Force
    } else {
        $dest = Join-Path $Tools "otelcol"
        New-Item -ItemType Directory -Force -Path $dest | Out-Null
        tar -xzf $file -C $dest      # tar.exe ships with Windows 10/11
        if ($LASTEXITCODE -ne 0) { throw "tar failed for $Archive" }
    }
}

Get-Tool "OTel Collector (contrib) $OtelVersion" `
    "https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v$OtelVersion/otelcol-contrib_${OtelVersion}_windows_amd64.tar.gz" `
    "otelcol-contrib_${OtelVersion}_windows_amd64.tar.gz" "otelcol\otelcol-contrib.exe"

Get-Tool "Prometheus $PrometheusVersion" `
    "https://github.com/prometheus/prometheus/releases/download/v$PrometheusVersion/prometheus-$PrometheusVersion.windows-amd64.zip" `
    "prometheus-$PrometheusVersion.windows-amd64.zip" "prometheus-$PrometheusVersion.windows-amd64\prometheus.exe"

Get-Tool "Grafana $GrafanaVersion (~200 MB, takes a while)" `
    "https://dl.grafana.com/oss/release/grafana-$GrafanaVersion.windows-amd64.zip" `
    "grafana-$GrafanaVersion.windows-amd64.zip" "grafana*\bin\*.exe"

# Grafana's folder name changed between releases; accept either form.
if (-not (Get-ChildItem $Tools -Directory -Filter "grafana*")) { throw "Grafana folder not found in $Tools" }

Remove-Item -Recurse -Force $Downloads
Write-Host ""
Write-Host "Done. Next:  powershell -ExecutionPolicy Bypass -File .\windows\start.ps1" -ForegroundColor Green
