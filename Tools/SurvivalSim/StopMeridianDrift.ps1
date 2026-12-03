# Meridian Drift - stop everything the launcher started.
#   1) saves the story (harness autosave)
#   2) closes the standalone game window (Unreal -game; the Unreal Editor itself is left alone)
#   3) stops the AI harness
#   4) stops the Ollama server (skip with -KeepOllama; the model is unloaded either way)
param([switch]$KeepOllama)

function Test-Url($url) { try { Invoke-RestMethod $url -TimeoutSec 2 | Out-Null; $true } catch { $false } }

if (Test-Url "http://127.0.0.1:8765/api/state") {
    try {
        Invoke-RestMethod "http://127.0.0.1:8765/api/control" -Method Post -ContentType "application/json" -Body '{"save": true, "name": "autosave"}' -TimeoutSec 5 | Out-Null
        Write-Host "Story saved (Tools\SurvivalSim\saves\autosave.json)."
    } catch { Write-Host "Could not save the story: $_" }
}

$game = Get-CimInstance Win32_Process -Filter "Name='UnrealEditor.exe'" | Where-Object { $_.CommandLine -match '\s-game(\s|$)' }
foreach ($p in $game) { Stop-Process -Id $p.ProcessId -Force -Confirm:$false; Write-Host "Closed the game window (pid $($p.ProcessId))." }
if (-not $game) { Write-Host "Game window was not running." }

$tun = Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" | Where-Object { $_.CommandLine -match '127\.0\.0\.1:8766' }
foreach ($p in $tun) { Stop-Process -Id $p.ProcessId -Force -Confirm:$false; Write-Host "Closed the public broadcast tunnel (pid $($p.ProcessId))." }
$viewer = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'broadcast[\\/]server\.py' }
foreach ($p in $viewer) { Stop-Process -Id $p.ProcessId -Force -Confirm:$false; Write-Host "Stopped the viewer server (pid $($p.ProcessId))." }

$harness = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'harness[\\/]server\.py' }
foreach ($p in $harness) { Stop-Process -Id $p.ProcessId -Force -Confirm:$false; Write-Host "Stopped the AI harness (pid $($p.ProcessId))." }
if (-not $harness) { Write-Host "AI harness was not running." }

if (Test-Url "http://127.0.0.1:11434/api/version") {
    try {
        $ps = Invoke-RestMethod "http://127.0.0.1:11434/api/ps" -TimeoutSec 3
        foreach ($m in $ps.models) {
            Invoke-RestMethod "http://127.0.0.1:11434/api/generate" -Method Post -ContentType "application/json" -Body (@{model = $m.name; keep_alive = 0} | ConvertTo-Json) -TimeoutSec 10 | Out-Null
            Write-Host "Unloaded model $($m.name)."
        }
    } catch {}
    if (-not $KeepOllama) {
        $oll = Get-CimInstance Win32_Process -Filter "Name='ollama.exe'" | Where-Object { $_.CommandLine -match '\sserve' }
        foreach ($p in $oll) { Stop-Process -Id $p.ProcessId -Force -Confirm:$false; Write-Host "Stopped the Ollama server (pid $($p.ProcessId))." }
    }
}
Write-Host "Meridian Drift stopped."
