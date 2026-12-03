# Meridian Drift - publish the view-only page to the internet from this PC.
#   1) starts the read-only viewer server (127.0.0.1:8766) if it isn't running
#   2) opens a free Cloudflare quick tunnel to it (no account, no router setup) and prints the public https URL
# Only the viewer server is published. The control room / harness (127.0.0.1:8765) stays private on this PC.
# Run the simulation itself with "Meridian Drift.cmd" as usual; type to the survivors there or in the control room.
param([switch]$LocalOnly)

$ErrorActionPreference = "Stop"
$sim = $PSScriptRoot
function Test-Url($url) { try { Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 2 | Out-Null; $true } catch { $false } }

if (-not (Test-Url "http://127.0.0.1:8766/health")) {
    Write-Host "Starting the viewer server..."
    Start-Process (Join-Path $sim ".venv\Scripts\python.exe") -ArgumentList "broadcast\server.py" -WorkingDirectory $sim -WindowStyle Minimized
    for ($i = 0; $i -lt 20 -and -not (Test-Url "http://127.0.0.1:8766/health"); $i++) { Start-Sleep 1 }
}
Write-Host "Viewer page on this PC: http://127.0.0.1:8766"
if ($LocalOnly) { return }

$cf = @((Join-Path $sim "bin\cloudflared.exe"), (Get-Command cloudflared -ErrorAction SilentlyContinue).Source,
        "$env:ProgramFiles\cloudflared\cloudflared.exe", "${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe") |
      Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $cf) {
    Write-Host "cloudflared is not installed. Install it once with:  winget install --id Cloudflare.cloudflared" -ForegroundColor Yellow
    Write-Host "(or put cloudflared.exe from https://github.com/cloudflare/cloudflared/releases into Tools\SurvivalSim\bin)"
    return
}

Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" | Where-Object { $_.CommandLine -match '127\.0\.0\.1:8766' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -Confirm:$false }
$log = Join-Path $sim "broadcast\tunnel.log"
Remove-Item $log -ErrorAction SilentlyContinue
Start-Process $cf -ArgumentList "tunnel --no-autoupdate --url http://127.0.0.1:8766 --logfile `"$log`"" -WindowStyle Hidden
Write-Host "Opening the public tunnel..."
$url = $null
for ($i = 0; $i -lt 40 -and -not $url; $i++) {
    Start-Sleep 1
    if (Test-Path $log) { $m = Select-String -Path $log -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1
                          if ($m) { $url = $m.Matches[0].Value } }
}
if (-not $url) { Write-Host "Tunnel did not come up; see $log" -ForegroundColor Red; return }
Set-Content (Join-Path $sim "broadcast\public_url.txt") $url
try { Set-Clipboard $url } catch {}
Write-Host ""
Write-Host "PUBLIC VIEWER LINK (copied to clipboard):  $url" -ForegroundColor Green
Write-Host "Share it anywhere. The link changes every time you start the broadcast."
Write-Host "Stop with 'Stop Meridian Drift.cmd' (stops the game, AI, viewer page and the tunnel)."
