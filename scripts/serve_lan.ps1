<#
Run Rambler for every device on this Wi-Fi:   powershell -ExecutionPolicy Bypass -File scripts\serve_lan.ps1

Browsers allow the microphone only over HTTPS, so this makes a certificate with mkcert (https://github.com/FiloSottile/mkcert).
It never changes the firewall and never installs a certificate; it prints those commands for you to run.
#>
param([int]$Port = 8443, [string]$Address = "")
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

if (-not $Address) {
    $nets = @(Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq "Up" })
    $net = $nets | Sort-Object { if ($_.NetAdapter.PhysicalMediaType -like "*802.11*") { 0 } else { 1 } } | Select-Object -First 1
    if (-not $net) { Write-Host "No network found. Connect to the Wi-Fi, or pass -Address <ip>."; exit 1 }
    $Address = @($net.IPv4Address)[0].IPAddress
}
if (-not (Get-Command mkcert -ErrorAction SilentlyContinue)) {
    Write-Host "mkcert is needed once, to make a certificate this computer and your phones can trust:"
    Write-Host "  winget install FiloSottile.mkcert"
    Write-Host "  mkcert -install"
    Write-Host "Then open a new terminal and run this script again."
    exit 1
}
if (-not (Test-Path "frontend\dist\room.html")) {
    Write-Host "Build the pages first:  npm --prefix frontend install; npm --prefix frontend run build"
    exit 1
}

New-Item -ItemType Directory -Force certs | Out-Null
$cert = "certs\$Address.pem"; $key = "certs\$Address-key.pem"        # a new address gets a new certificate
if (-not ((Test-Path $cert) -and (Test-Path $key))) {
    $ErrorActionPreference = "Continue"                              # mkcert reports its progress on stderr
    & mkcert -cert-file $cert -key-file $key $Address localhost 127.0.0.1
    if ($LASTEXITCODE -ne 0) { Write-Host "mkcert could not make the certificate."; exit 1 }
    $ErrorActionPreference = "Stop"
}

$env:PUBLIC_URL = "https://${Address}:$Port"
Write-Host ""
Write-Host "Rambler:  $env:PUBLIC_URL     (for every device; Ctrl+C stops it)"
Write-Host "On this computer only, https://localhost:$Port can also open every past session."
Write-Host ""
Write-Host "First time only:"
Write-Host " 1. Let devices on private networks reach it. In PowerShell as administrator:"
Write-Host "    New-NetFirewallRule -DisplayName 'Rambler' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -Profile Private"
Write-Host " 2. On each phone or other computer, install and trust rootCA.pem from this folder:  $(& mkcert -CAROOT)"
Write-Host "    iPhone: also switch it on in Settings > General > About > Certificate Trust Settings."
Write-Host "    Never share rootCA-key.pem. Whoever has it can imitate any website to those devices."
Write-Host ""
# One worker: a live session is held in the memory of one process.
& .venv\Scripts\python.exe -m uvicorn rambler.server:app --app-dir backend --host 0.0.0.0 --port $Port --ssl-certfile $cert --ssl-keyfile $key
