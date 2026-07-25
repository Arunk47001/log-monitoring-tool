<#
.SYNOPSIS
    Prints the public Cloudflare quick-tunnel URL for the Grafana demo.

.DESCRIPTION
    Start the tunnel first:

        docker compose --profile demo up -d

    then run this script. It waits for cloudflared to negotiate a tunnel and
    prints the https://<random>.trycloudflare.com URL, which serves Grafana.

    The URL changes every time the cloudflared container restarts.
#>

[CmdletBinding()]
param(
    # How long to wait for the tunnel to come up, in seconds.
    [int]$TimeoutSeconds = 60
)

$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

$running = docker compose ps --status running --services 2>$null
if ($running -notcontains 'cloudflared') {
    Write-Host "The 'cloudflared' container is not running." -ForegroundColor Yellow
    Write-Host "Start it with:  docker compose --profile demo up -d"
    exit 1
}

Write-Host "Waiting for the Cloudflare tunnel..." -ForegroundColor Cyan
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
$url = $null

while ((Get-Date) -lt $deadline) {
    $logs = docker compose logs cloudflared 2>&1 | Out-String
    $match = [regex]::Match($logs, 'https://[a-z0-9-]+\.trycloudflare\.com')
    if ($match.Success) { $url = $match.Value; break }
    Start-Sleep -Milliseconds 750
}

if (-not $url) {
    Write-Host "No tunnel URL found after $TimeoutSeconds seconds." -ForegroundColor Red
    Write-Host "Check the logs with:  docker compose logs cloudflared"
    exit 1
}

Write-Host ""
Write-Host "  Public Grafana URL:  $url" -ForegroundColor Green
Write-Host ""
Write-Host "  Anyone with this link can view the dashboards without logging in."
Write-Host "  Close it with:  docker compose --profile demo rm -sf cloudflared"
Write-Host ""

# Copy to the clipboard when that is available.
if (Get-Command Set-Clipboard -ErrorAction SilentlyContinue) {
    $url | Set-Clipboard
    Write-Host "  (copied to clipboard)" -ForegroundColor DarkGray
}
