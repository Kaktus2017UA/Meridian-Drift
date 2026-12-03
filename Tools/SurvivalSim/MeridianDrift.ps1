# Meridian Drift - one-click launcher for the standalone survival simulation.
#   1) Ollama on the Intel Arc iGPU (if not already running)
#   2) the AI harness + control room (if not already running)
#   3) the game in its own window (Unreal -game, no editor)
param([switch]$Fullscreen, [switch]$NewStory, [switch]$NoControlRoom,
      [ValidateSet('', 'codex', 'local', 'scripts')][string]$AI = '', [string]$Model = '', [string]$Effort = '', [int]$Width = 1600, [int]$Height = 900)

$ErrorActionPreference = "Stop"
$sim = $PSScriptRoot
$project = Resolve-Path (Join-Path $sim "..\..\GalaxyAtlasDemo.uproject")
# Unreal Editor: $env:UE_EDITOR if set, else the Epic Games Launcher install of UE 5.8 (registry), else the default folder
$engine = $env:UE_EDITOR
if (-not $engine) {
    $root = (Get-ItemProperty "HKLM:\SOFTWARE\EpicGames\Unreal Engine\5.8" -ErrorAction SilentlyContinue).InstalledDirectory
    if (-not $root) { $root = "C:\Program Files\Epic Games\UE_5.8" }
    $engine = Join-Path $root "Engine\Binaries\Win64\UnrealEditor.exe"
}
if (-not (Test-Path $engine)) { throw "Unreal Editor 5.8 not found at $engine. Set UE_EDITOR to the full path of UnrealEditor.exe." }

function Test-Url($url) { try { Invoke-RestMethod $url -TimeoutSec 2 | Out-Null; $true } catch { $false } }

# 1) Ollama
if (-not (Test-Url "http://127.0.0.1:11434/api/version")) {
    Write-Host "Starting Ollama (Intel Arc iGPU, Vulkan)..."
    Start-Process cmd.exe -ArgumentList "/c `"`"$sim\start_ollama.cmd`" > `"$sim\ollama_server.log`" 2>&1`"" -WindowStyle Hidden
    for ($i = 0; $i -lt 30 -and -not (Test-Url "http://127.0.0.1:11434/api/version"); $i++) { Start-Sleep 1 }
}

# 2) Harness
if (-not (Test-Url "http://127.0.0.1:8765/api/state")) {
    Write-Host "Starting the AI harness..."
    $hargs = @("harness\server.py") + $(if ($NewStory) { @("--new") } else { @() })
    Start-Process (Join-Path $sim ".venv\Scripts\python.exe") -ArgumentList $hargs -WorkingDirectory $sim -WindowStyle Minimized
    for ($i = 0; $i -lt 40 -and -not (Test-Url "http://127.0.0.1:8765/api/state"); $i++) { Start-Sleep 1 }
}
if ($AI) {
    $choice = @{ provider = $AI }
    if ($Model) { $choice[$(if ($AI -eq "codex") { "codex_model" } else { "local_model" })] = $Model }
    if ($Effort) { $choice["effort"] = $Effort }
    try { $r = Invoke-RestMethod "http://127.0.0.1:8765/api/ai" -Method Post -ContentType "application/json" -Body ($choice | ConvertTo-Json) -TimeoutSec 15; Write-Host "AI: $($r.in_use)" }
    catch { Write-Host "Could not set the AI ($AI $Model): $($_.ErrorDetails.Message)" -ForegroundColor Yellow }
}
if (-not $NoControlRoom) { Start-Process "http://127.0.0.1:8765" }

# 3) Game window
$mode = if ($Fullscreen) { "-fullscreen" } else { "-windowed -ResX=$Width -ResY=$Height" }
Write-Host "Launching Meridian Drift..."
Start-Process $engine -ArgumentList "`"$project`" /Game/AlienPlanet/Maps/Lvl_AlienPlanet -game $mode -nosplash -log=MeridianDrift.log"
Write-Host "In game: T = talk to survivors, 1 = free drone (WASD/mouse, E/Q, Shift), 2 = director cam, 3-6 follow, 7-0 fixed cams, H = help."
