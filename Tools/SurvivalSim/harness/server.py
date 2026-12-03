"""Survival simulation harness: FastAPI server for the Unreal bridge, the control room UI and the stream overlay.
Run: start_harness.cmd  (or .venv\\Scripts\\python harness\\server.py)"""
import asyncio
import json
import logging
import os
import sys

import uvicorn
from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from director import Director  # noqa: E402
from codex import AIRouter, Codex  # noqa: E402
from llm import OllamaClient  # noqa: E402
from sim import Sim  # noqa: E402
from voice import Voice  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("harness")

CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
CATALOG = json.load(open(os.path.join(ROOT, "catalog.json"), encoding="utf-8"))
SITE = json.load(open(os.path.join(ROOT, "site.json"), encoding="utf-8"))
SITE.setdefault("ship_scale", 1.6)

app = FastAPI(title="Meridian Drift survival harness")
os.makedirs(os.path.join(ROOT, "saves"), exist_ok=True)
llm = AIRouter(OllamaClient(CFG["ollama"]), Codex(CFG["codex"], os.path.join(ROOT, "saves", "codex_usage.json")), CFG["ai"],
               os.path.join(ROOT, "saves", "ai_settings.json"))
voice = Voice(CFG["voice"], CFG["agents"])
sim = Sim(CFG, CATALOG, SITE, llm, voice, os.path.join(ROOT, "saves"))
sim.director = Director(sim)


@app.on_event("startup")
async def startup():
    if "--new" not in sys.argv and sim.load():
        log.info("resumed saved story")
        sim.director.done_beats.add(("opening", 0))
    ok = await llm.ensure_server()
    log.info("ollama reachable: %s (fallback model %s); AI: %s", ok, CFG["ollama"]["model"], llm.cfg["model"])
    asyncio.create_task(llm.worker())
    asyncio.create_task(sim.decision_loop())
    asyncio.create_task(sim.world_loop())
    asyncio.create_task(sim.autosave_loop())


# ---------------------------------------------------------------- bridge (Unreal editor)
@app.post("/bridge/sync")
async def bridge_sync(req: Request):
    return JSONResponse(sim.on_bridge_sync(await req.json()))


@app.get("/bridge/config")
async def bridge_config():
    return {"agents": CFG["agents"], "catalog": CATALOG, "site": SITE}


# ---------------------------------------------------------------- operator API
@app.get("/api/state")
async def state():
    return sim.world.to_dict() | {"minds": sim.minds_state(), "bridge": sim.bridge_state(),
                                  "llm": llm.stats | {"busy": llm.busy, "queue": llm.queue.qsize(), "model": llm.cfg["model"]},
                                  "agents": CFG["agents"], "player": CFG["player"], "catalog_items": list(CATALOG["items"].keys()),
                                  "places": list(sim.world.places.keys()), "tts": voice.enabled, "calls": sim.calls[-30:]}


@app.post("/api/chat")
async def chat(req: Request):
    b = await req.json()
    text = (b.get("text") or "").strip()
    if text:
        sim.speak("player", text, to=b.get("to", ""), radio=b.get("mode", CFG["player"]["comms_default"]) == "radio")
    return {"ok": True}


@app.post("/api/rescue")
async def rescue(req: Request):
    b = await req.json()
    sim.set_rescue(b.get("hours", CFG["sim"].get("default_rescue_eta_hours", 72)), bool(b.get("announce")))
    return {"ok": True}


@app.post("/api/view")
async def view(req: Request):
    b = await req.json()
    sim.cmd(op="view", **{k: v for k, v in b.items() if k in ("mode", "target", "cam")})
    return {"ok": True}


@app.get("/api/ai")
async def ai_options():
    return await llm.options()


@app.post("/api/ai")
async def ai_choose(req: Request):
    err = await llm.choose(await req.json())
    return JSONResponse({"ok": not err, "error": err} | (await llm.options()), status_code=400 if err else 200)


@app.post("/api/calls/dismiss")
async def dismiss_calls():
    for c in sim.calls:
        c["answered"] = True
    sim.publish("calls", sim.calls[-30:])
    return {"ok": True}


@app.post("/api/scenario")
async def scenario(req: Request):
    b = await req.json()
    if b.get("text"):
        sim.director.submit(b["text"])
    return {"ok": True}


@app.post("/api/spawn")
async def spawn(req: Request):
    b = await req.json()
    sim.director.spawn_direct(b.get("type"), b.get("near", "wreck_rear"))
    return {"ok": True}


@app.post("/api/control")
async def control(req: Request):
    b = await req.json()
    if "paused" in b:
        sim.world.paused = bool(b["paused"])
    if "tts" in b:
        voice.enabled = bool(b["tts"])
    if "speed" in b:
        CFG["sim"]["sim_minutes_per_real_second"] = max(0.1, min(10.0, float(b["speed"])))
    if b.get("save"):
        sim.save(b.get("name", "manual"))
    if "skip_to_hour" in b:
        # jump the clock forward to the next time it is this hour (needs don't accrue for the skipped time)
        w = sim.world
        target = float(b["skip_to_hour"]) % 24
        ahead = (target - w.hour()) % 24 or 24
        if w.rescue_eta is not None and "rescued" not in w.flags and w.minutes + ahead * 60 > w.rescue_eta - 30:
            ahead = max(0.0, (w.rescue_eta - 30 - w.minutes) / 60)   # never skip past the rescue landing
        w.minutes += ahead * 60
        sim.event(f"(Mission Control skipped ahead {ahead:.1f} hours to {w.clock_text()[0]})", kind="system")
    return {"ok": True}


@app.post("/api/stt")
async def stt(audio: UploadFile = File(...)):
    data = await audio.read()
    text = await asyncio.get_running_loop().run_in_executor(None, voice.transcribe, data, ".webm")
    return {"text": text}


@app.get("/api/stream")
async def stream(req: Request):
    q = asyncio.Queue(maxsize=200)
    sim.listeners.append(q)

    async def gen():
        try:
            while not await req.is_disconnected():
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {json.dumps(msg)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            sim.listeners.remove(q)
    return StreamingResponse(gen(), media_type="text/event-stream")


# ---------------------------------------------------------------- pages
@app.get("/")
async def index():
    return FileResponse(os.path.join(HERE, "web", "index.html"))


@app.get("/overlay")
async def overlay():
    return FileResponse(os.path.join(HERE, "web", "overlay.html"))


if __name__ == "__main__":
    uvicorn.run(app, host=CFG["server"]["host"], port=CFG["server"]["port"], log_level="warning")
