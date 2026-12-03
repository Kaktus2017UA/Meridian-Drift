# Meridian Drift — AI survival simulation (prototype)

Four AI survivors (Mara, Jonah, Lena, Viktor) believe they are the real crew of the crashed transport *Meridian Drift*.
**You are Earth Mission Control.** They reach you over the "QLink deep-space relay" from the comms console beside the
cockpit; your replies come to them over their suit radios. They think a rescue ship is days away and must survive
until it lands. You watch the planet through survey-drone cameras.

## Run as a separate application (recommended)
Double-click **`Meridian Drift.cmd`** in the project folder. It starts Ollama (Intel Arc iGPU) and the harness if they
aren't running, opens the control room, and launches the game in its own window (Unreal `-game`, no editor).
Options: `-Fullscreen`, `-NewStory`, `-NoControlRoom`, `-Width 1920 -Height 1080`.

In-game keys: **T / Enter** type a transmission to the survivors (Enter sends, Esc cancels) ·
**1** free drone (WASD + mouse, E/Q up/down, Shift fast; moving from any camera also takes the drone) ·
**2** director cam · **3-6** follow Mara/Jonah/Lena/Viktor · **7-0** overview/cockpit/lake/cargo · **H** hide help.
The HUD shows the dialogue log, the clock, the active camera, waiting calls and the rescue ETA.

**Stop:** double-click **`Stop Meridian Drift.cmd`** (project folder). It saves the story, closes the game window,
stops the AI harness and the Ollama server (`-KeepOllama` leaves Ollama running; the model is unloaded either way).
Closing only the game window pauses the story clock; the harness keeps running until you stop it.

This is not a cooked package: it needs Unreal Engine 5.8 installed, because the bridge runs on Unreal's Python
(packaged games have no Python; a packaged build would need the bridge rewritten in C++ with Visual Studio).

## Run inside the editor
1. Start Unreal and open `Lvl_AlienPlanet` (the bridge starts with the editor via `Content/Python/init_unreal.py`).
2. `start_all.cmd` — starts Ollama (`OLLAMA_VULKAN=1`, `CUDA_VISIBLE_DEVICES=-1`, `OLLAMA_CONTEXT_LENGTH=4096`)
   and the harness, and opens the control room at http://127.0.0.1:8765 (`start_harness.cmd --new` = fresh story).
3. Press **Play**. You spawn as the survey drone (WASD + mouse, E/Q up/down; game mode `BP_MissionControlGameMode`).

## AI: Codex on a ChatGPT sign-in (default), Ollama as fallback
`harness/codex.py` runs the Codex CLI (`codex_cli/`, restore with `npm install --prefix codex_cli @openai/codex`). One
request plans 3-6 steps for every survivor who needs it; a scripted autopilot (`Sim.autopilot`) handles drinking, eating,
treatment, light, rest, crates and buildable projects instantly while the AI thinks or is unavailable.
Locked down: user config/plugins ignored, shell/browser/web/MCP tools disabled, empty read-only folder, no session files,
API-key variables removed. Choose in the control room's **AI** panel (Codex model + effort / local model / scripts only, and the fallback; remembered in
`saves/ai_settings.json`) or at launch: `Meridian Drift.cmd -AI codex|local|scripts -Model <name> -Effort <level>`.
Budget: `codex.max_requests` (300) per `budget_window_h` (5), `chat_reserve` (60) kept for answering Earth; on a limit or
error Codex pauses and the fallback `ollama.model` takes over. Usage is counted in `saves/codex_usage.json`.

## Building and resources
Trees, boulders, hull plates and pod bushes around the wreck (`SimNode` actors) are harvested with `gather`; trees fall and
leave a stump, everything regrows after 30 sim hours. Material is carried on the back, delivered to a site's stockpile, and
`work_on` raises the structure piece by piece (camp, water still, shelter, food plot, distress beacon). Costs, tools and node
yields are in `catalog.json`; sites are in `site.json`. Level setup, in this order (editor):
`Tools/AlienPlanet/ue_fix_meshes.py` -> `ue_build_pcg.py` -> `ue_bridge/ue_survival_kit.py` -> `ue_bridge/ue_resources.py`,
then RebuildNavigation and wait for it to finish BEFORE saving.

## Public view-only page (broadcast)
Viewers anywhere see the game screen (top), the survivors' dialogue (bottom), a live viewer counter, the clock and
the rescue countdown. They can't do anything: the page has no inputs and the server has no routes that change anything.
Your PC is the server: `broadcast/server.py` (127.0.0.1:8766) captures only the game window and mirrors the public
dialogue from the harness; a free Cloudflare quick tunnel gives it a public https link.
1. Start the simulation as usual (`Meridian Drift.cmd`).
2. Double-click **`Start Broadcast.cmd`**: prints the public link and copies it to the clipboard (new link each start).
   One-time setup: `winget install --id Cloudflare.cloudflared`. `-LocalOnly` = just http://127.0.0.1:8766.
3. Talk to the survivors as usual (control room or T in game); your Earth messages appear on the public page.
4. `Stop Meridian Drift.cmd` also closes the tunnel and the viewer server.
Bandwidth: every viewer streams from your upload (~1.5-2 Mbit/s each at 960 px / 6 fps; capped at 60 viewers).
Tune with env vars MD_BROADCAST_FPS / _WIDTH / _QUALITY / _MAX. Viewers also see the in-game HUD (incl. what you type).

## Survival kit: power, light, tools, food
- **Power:** the portable generator (6 h per fuel canister, needs a canister next to it) or the emergency power cell
  (10 h; recharges beside a running generator). Survivors switch things on/off with the `use` action.
- **Light:** two floodlight rigs (one by the cockpit with the power cell, one by the generator) need power within 15 m;
  camp lanterns have their own 14 h battery and can be carried. Each has a real light in Unreal. At night the planet
  is lit by dim blue moonlight, survivors get a "DARK" prompt naming the nearest lights, and staying lit keeps morale up.
- **Tools and food:** an equipment crate (axe, handsaw, spade, cooking pot, lantern) by the cargo hold, meal packs,
  firewood in the debris field, tree pods at the grove. New action `gather wood|food` (grove / debris field).
  Food eaten by a fire with the cooking pot is cooked (more filling, no risk); raw tree pods can make them sick.
- **Projects:** camp (needs firewood), shelter (axe + handsaw + hammer; better rest, easier nights), food plot
  (spade + tree pods; fresh pods every 12 h), water purifier, distress beacon.
- When thirst, hunger or injuries get serious, survivors get an "URGENT" prompt naming the nearest water / food / medkit.
- Level setup script: `ue_bridge/ue_survival_kit.py` (run after `ue_sim_actors.py`); models from Poly Haven (CC0).

## Control room
- **Incoming uplink calls** — survivors' messages to Earth; *Reply* pre-fills the uplink, *look* points a camera at the caller.
- **Uplink** (bottom of the feed) — type or hold the mic (local Whisper). Name a survivor to address them; otherwise the last caller answers.
- **Rescue** — set the ETA (hours); *Set & announce* broadcasts it. When it runs out the rescue ship lands.
- **Cameras** — free drone, Director (auto: cuts to whoever speaks or calls Earth), fixed shots (overview, cockpit, lake, cargo hold), follow-cam per survivor.
- **Skip to** dusk / night / morning (never skips past the rescue landing).
- **Director** — scenario text / presets and item drops; survivors only experience the result.
- Stream overlay for OBS: http://127.0.0.1:8765/overlay

## Layout
- `harness/` — server, Ollama client, world rules, minds (`call_earth` action), sim core, director, voice, web UI, `config.json`.
- `catalog.json` — items, projects (camp, distress beacon, water purifier), places (comms console = `wreck_front`).
- `ue_bridge/` — `sim_bridge.py` (Play-In-Editor bridge + cameras), `ue_sim_actors.py` (survivors + prop pools),
  `ue_observer_setup.py` (drone pawn, game mode, camera rig). Saves: `saves/autosave.json`.

## Known limits
- Editor Play mode only (no Visual Studio here, so no C++ module for packaged builds).
- Ollama runs on the Intel Arc iGPU (`OLLAMA_IGPU_ENABLE=1`, `GGML_VK_VISIBLE_DEVICES=0` in `start_ollama.cmd`),
  leaving the RTX 5070 to Unreal. Default model `qwen3:4b` (~7 s per decision); switch to any installed model
  (e.g. `qwen35-uncensored`, ~78 s to load, slower but richer) in the control room's **AI model** panel. The previous
  model is unloaded on switch. The sim clock pauses whenever Unreal is not in Play mode.
- Survivors are UE mannequins with idle/walk animation only.
