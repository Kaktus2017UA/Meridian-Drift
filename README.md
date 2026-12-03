# Meridian Drift

**An AI survival story on an alien planet, built in Unreal Engine 5.8.**

Four AI survivors (Mara, Jonah, Lena and Viktor) believe they are the real crew of the crashed transport *Meridian Drift*.
They gather wood and stone, build a camp and a shelter, ration water, treat injuries and argue about what to do next.
**You are Earth Mission Control.** You watch them through survey-drone cameras and talk to them over the radio.
They think a rescue ship is on its way. You decide what they're told.

The survivors are driven by **Codex CLI** on a ChatGPT plan, with a **local Qwen model in Ollama** as a free fallback
and scripted survival behaviour underneath. No paid API key is needed.

![Crash site seen from the overview camera](docs/screenshots/crash_site_overview.jpg)

| | |
|---|---|
| ![A survivor harvesting a hull plate](docs/screenshots/survivor_follow_cam.jpg) | ![In-game HUD with dialogue and the Earth radio box](docs/screenshots/in_game_hud.jpg) |
| ![The planet's landscape](docs/screenshots/landscape.jpg) | ![Mission Control web control room](docs/screenshots/control_room.jpg) |

> [!WARNING]
> **Public alpha (v0.1.0). This project is under active development.** Expect breaking changes, incomplete features
> and rough edges. See [Project status](#project-status-public-alpha) for the known technical limitations.

## Project status: public alpha

Meridian Drift is an experimental prototype published for preview and feedback, not a finished game. Current technical
limitations:

- **Agent memory is bounded.** Every AI request is stateless; a survivor's context is rebuilt each turn from a
  short-term window (the last 10 perceived events and the last 4 action results) plus a persistent long-term memory:
  notes the survivor chooses to "remember", saved with the story and kept across sessions. The long-term store is
  capped at the 10 most recent notes (8 sent per request), and older notes and events are dropped rather than
  summarised or retrieved, so survivors can still lose track of earlier decisions. A redesigned memory layer, combining a knowledge graph with an
  LLM-maintained wiki ("LLM wiki") for long-term memories, is being tested locally and is not yet committed to this
  repository.
- **Action handling is being reworked.** The AI currently returns actions in a fixed JSON schema
  (structured output), which the harness validates and maps to in-game operations. An MCP-based (Model Context
  Protocol) tool interface for actions is under testing and is not enabled in this build. The action set, schema and
  prompts will change.
- **No stability guarantees.** Save files (`saves/*.json`), `config.json`, `catalog.json` and the local HTTP API between
  Unreal, the harness and the control room are internal and can change between versions without migration.
- **Editor-hosted runtime.** The game runs through the Unreal Editor in `-game` mode; the bridge depends on Unreal's
  Python plugin, so there is no packaged/shipping build yet.
- **Limited testing.** Tested on one Windows 11 configuration (RTX 5070, Intel Arc iGPU, 32 GB RAM) with
  Codex `gpt-6-luna` and Ollama `qwen3:4b`. Other GPUs, models and AI providers may behave differently.
- **Codex integration relies on the Codex CLI's current behaviour** (`codex exec`, its JSON event stream and feature
  flags). CLI updates can break it; the harness then falls back to the local model or scripts.

Bug reports and suggestions are welcome as GitHub issues.

## What it does

- **A living crash site.** Survivors chop alien trees (they fall and regrow), break boulders, strip hull plates and pick
  bushes, carry the material on their backs and build a camp, water still, shelter, food plot and distress beacon
  stage by stage. They need water, food and rest; they get sick from the lake, injured, tired and scared of the dark.
- **Power and light.** A fuel generator and an emergency power cell run floodlights; lanterns can be carried.
- **AI that acts, not only talks.** One Codex request plans the next 3–6 actions and the dialogue for several survivors
  at once. A scripted autopilot handles urgent needs instantly while the AI thinks.
- **Mission Control.** Talk to the survivors in the game (press **T**) or in a web control room: answer their calls,
  set the rescue ETA, switch cameras, skip to dusk or morning, drop items, steer the story.
- **Public view-only page.** Stream the game screen and dialogue to anyone through a free Cloudflare link served from your
  own PC, with a live viewer counter. Viewers can only watch.

## How the AI works

| Layer | What | Cost |
|---|---|---|
| **Codex CLI** (default) | Runs `codex exec` on your ChatGPT sign-in. Each request is locked down: no tools, no shell, no web, an empty read-only folder, nothing saved, API-key variables removed. A rolling budget (300 requests per 5 hours, 60 kept for answering Earth) protects your plan allowance. | Included in a ChatGPT plan |
| **Ollama + Qwen** (fallback) | `qwen3:4b` by default, on the integrated Intel Arc GPU so the main GPU stays free for Unreal. Bigger models can be chosen in the control room. Takes over automatically if Codex fails or runs out. | Free, local |
| **Scripts** | Survival autopilot (drink, eat, treat, light, rest, harvest, build). Runs when no AI is available, or on its own with `-AI scripts`. | Free |

You can switch between Codex models, local models and scripts at any time in the control room's **AI** panel.

## Requirements

| | Needed for | Notes |
|---|---|---|
| Windows 10/11, 64-bit | everything | Tested on Windows 11 |
| **Unreal Engine 5.8** | the game | From the Epic Games Launcher. No Visual Studio needed (Blueprint + Python project) |
| GPU with Nanite / Lumen support, 16 GB+ RAM | the game | Tested with an RTX 5070, 32 GB RAM. ~15 GB free disk (content + shader cache) |
| **Python 3.12** | AI server, control room | python.org installer |
| **Node.js** 20+ | Codex CLI | Only for the Codex AI |
| **ChatGPT plan** (Plus or higher) | Codex CLI | Optional. Without it, use the local model or scripts |
| **Ollama** | local Qwen model | Optional, recommended as the fallback |
| **cloudflared** | public view-only page | Optional |

## Installation

### 1. Get the project
Use a **short folder path** (under 100 characters, for example `C:\Projects\Meridian-Drift`): some asset files have
long names and Windows refuses paths over 260 characters.
```powershell
cd C:\Projects
git clone https://github.com/Kaktus2017UA/Meridian-Drift.git
cd Meridian-Drift
```

### 2. Add the art (from the release)
The Unreal content (~3 GB: level, terrain, scanned rocks and plants, props) is too large for git.
Download **both** `Meridian-Drift-Content-part1.zip` and `Meridian-Drift-Content-part2.zip` from the
[latest release](https://github.com/Kaktus2017UA/Meridian-Drift/releases/latest) and extract them into the project folder,
so that you get `Content\AlienPlanet\...`.

### 3. Add Epic's First Person template content
The survivors use Epic's mannequins and animations, which can't be shared here. Copy them from a template project:
1. In the Epic Games Launcher, create a new **Unreal Engine 5.8 → Games → First Person** project (Blueprint) anywhere.
2. Copy these folders from its `Content` folder into this project's `Content` folder:
   `Characters`, `FirstPerson`, `Input`, `LevelPrototyping`.

*(Optional: this project raised `BP_FirstPersonCharacter`'s buoyancy from 1.0 to 1.12, which only matters if you
walk into the lake as the first-person character.)*

### 4. Python environment for the AI server
```powershell
cd Tools\SurvivalSim
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
cd ..\..
```

### 5. Choose the AI (one or more)

**Codex on your ChatGPT plan** (default):
```powershell
npm install --prefix Tools\SurvivalSim\codex_cli
Tools\SurvivalSim\codex_cli\node_modules\.bin\codex.cmd login
```
Sign in with your ChatGPT account (not an API key). The default model is `gpt-6-luna` at low effort; the control room
lists every model your plan offers.

**Local model with Ollama** (fallback or main):
```powershell
ollama pull qwen3:4b
```
`Tools\SurvivalSim\start_ollama.cmd` and the `ollama.server_env` block in `Tools\SurvivalSim\harness\config.json` run
Ollama on the integrated GPU (Vulkan device 0). On a PC without an Intel/AMD iGPU, remove those GPU lines so Ollama picks
the GPU itself.

**Neither:** start with `-AI scripts` (survivors act, but don't talk).

### 6. Optional: public view-only page
```powershell
winget install --id Cloudflare.cloudflared
```

## Running

| | Command (double-click or run from the project folder) |
|---|---|
| Start the game, AI server and control room | `Meridian Drift.cmd` |
| … with a specific AI | `Meridian Drift.cmd -AI codex` · `-AI local` · `-AI scripts` (plus `-Model <name> -Effort low`) |
| Start a brand-new story | `Meridian Drift.cmd -NewStory` *(overwrites the saved story: back up `Tools\SurvivalSim\saves\autosave.json`)* |
| Go public (after the game window is up) | `Start Broadcast.cmd` (prints a new public link each time) |
| Stop everything (saves the story) | `Stop Meridian Drift.cmd` |

If Unreal isn't in the default folder, set `UE_EDITOR` to the full path of `UnrealEditor.exe` first.

The first launch compiles shaders and can take 10–20 minutes. The control room opens at http://127.0.0.1:8765.

**In-game keys:** **T** talk to the survivors · **1** free drone (WASD + mouse, E/Q up/down, Shift fast) ·
**2** director camera · **3–6** follow Mara / Jonah / Lena / Viktor · **7–0** overview / cockpit / lake / cargo ·
**H** hide help. Keep the game window open (not minimised) while streaming.

## Project layout

| Path | What |
|---|---|
| `Tools/SurvivalSim/harness/` | AI server (FastAPI): world rules, survivor minds, Codex and Ollama clients, director, control room web UI, `config.json` |
| `Tools/SurvivalSim/ue_bridge/` | Python running inside Unreal: moves survivors, cameras, building, harvesting, HUD; level setup scripts |
| `Tools/SurvivalSim/broadcast/` | Public view-only page and window capture |
| `Tools/SurvivalSim/catalog.json`, `site.json` | Items, recipes, projects, resource nodes, build sites |
| `Tools/AlienPlanet/` | Scripts that generated and built the level: terrain, alien trees, crashed ship, audio, Poly Haven import, PCG, materials |
| `Content/Python/init_unreal.py` | Starts the bridge when Unreal starts |
| `docs/screenshots/` | The images above |

More detail on the simulation, the control room and the broadcast: [Tools/SurvivalSim/README.md](Tools/SurvivalSim/README.md).

## Privacy and safety

- Everything runs on your PC. The AI server and control room listen on `127.0.0.1` only.
- The public page publishes **only** the game window and the survivors' dialogue, through a temporary Cloudflare link
  that changes every time. It has no inputs, and the control room is never exposed.
- Viewers can see whatever is on the game screen, including what you type in the in-game Earth box.
- Codex runs with tools disabled and in an empty read-only folder, so it can't read or change your files.

## Known limits

- Runs only through the Unreal Editor (`-game`); there's no packaged build, because the bridge uses Unreal's Python.
- The campfire is simple geometry, and chopping reuses a punch animation.
- The stream is 6 fps, about 1.5 Mbit/s of upload per viewer, capped at 60 viewers.
- There are no setup or story-selection screens yet.

## Team

**Yaroslav Klochnyk** and **Claude** 😉

## License

The code and project files in this repository are released under the [MIT License](LICENSE).
Third-party art in the release zips keeps its own licence (see Credits below), and Epic Games' template content is
covered by the Unreal Engine EULA.

## Credits

- 3D scans, props and textures: [Poly Haven](https://polyhaven.com) (CC0). Full list with links:
  [SourceAssets/PolyHaven/provenance.json](SourceAssets/PolyHaven/provenance.json).
- Moon textures: [Solar System Scope](https://www.solarsystemscope.com/textures/) (CC BY 4.0), based on NASA imagery, recoloured.
- Terrain, alien trees, crashed ship and ambient audio: generated by the scripts in `Tools/AlienPlanet/`.
- Mannequins and animations: Epic Games' Unreal Engine First Person template (not included).
- Built with Unreal Engine 5.8, Python, Codex CLI, Ollama + Qwen, and Claude Code.
