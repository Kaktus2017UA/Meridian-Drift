"""Meridian Drift public viewer server (read-only).

Runs on this PC at 127.0.0.1:8766 and is published to the internet only through a tunnel (start_broadcast).
Viewers get ONE WebSocket that carries:
  * JPEG frames of the game window (captured with PrintWindow, so only the game window is ever shown),
  * the public dialogue (speech, radio, Earth uplink, story beats) mirrored from the local harness,
  * the live viewer count.
There is no route that changes anything: the harness/control room (127.0.0.1:8765) is never exposed, and anything a
viewer sends over the socket is ignored.
"""
import asyncio
import ctypes
import ctypes.wintypes as wt
import io
import json
import os
import threading
import time

import httpx
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, Response
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
HARNESS = "http://127.0.0.1:8765"
PORT = int(os.environ.get("MD_BROADCAST_PORT", "8766"))
FPS = float(os.environ.get("MD_BROADCAST_FPS", "6"))
WIDTH = int(os.environ.get("MD_BROADCAST_WIDTH", "960"))
QUALITY = int(os.environ.get("MD_BROADCAST_QUALITY", "62"))
MAX_VIEWERS = int(os.environ.get("MD_BROADCAST_MAX", "60"))
PUBLIC_KINDS = {"speech", "radio", "uplink", "director", "global", "death"}

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


# ------------------------------------------------------------------ game-window capture (Win32 PrintWindow)
user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
# deliberately NOT DPI-aware: PrintWindow renders at the window's logical size, so the client rect must be logical too
# (DPI-aware sizes left the picture in the top-left corner on a 150 % display)


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


def find_game_window():
    """The standalone game window (title 'GalaxyAtlasDemo (64-bit ...)'), or the editor during Play-In-Editor."""
    found = []
    PROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)

    def cb(h, _):
        if user32.IsWindowVisible(h):
            n = user32.GetWindowTextLengthW(h)
            b = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(h, b, n + 1)
            t = b.value
            if t.startswith("GalaxyAtlasDemo (64-bit"):
                found.insert(0, h)
        return True
    user32.EnumWindows(PROC(cb), 0)
    return found[0] if found else None


def grab(hwnd):
    r = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    if w < 64 or h < 64 or user32.IsIconic(hwnd):
        return None
    hdc = user32.GetDC(hwnd)
    mdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mdc, bmp)
    try:
        user32.PrintWindow(hwnd, mdc, 3)            # PW_CLIENTONLY | PW_RENDERFULLCONTENT (works for D3D windows)
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
        img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    finally:
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(hwnd, hdc)
    if img.width > WIDTH:
        img = img.resize((WIDTH, round(img.height * WIDTH / img.width)), Image.BILINEAR)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=QUALITY, optimize=False)
    return out.getvalue()


class Capture(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.frame, self.frame_id, self.hwnd, self.status = None, 0, None, "starting"
        self.last_ms = 0.0

    def run(self):
        while True:
            t0 = time.time()
            if not viewers:                         # nobody watching: don't burn CPU, just keep the window handle fresh
                if not self.hwnd or not user32.IsWindow(self.hwnd):
                    self.hwnd = find_game_window()
                time.sleep(0.5)
                continue
            try:
                if not self.hwnd or not user32.IsWindow(self.hwnd):
                    self.hwnd = find_game_window()
                jpg = grab(self.hwnd) if self.hwnd else None
                if jpg:
                    self.frame, self.frame_id, self.status = jpg, self.frame_id + 1, "live"
                else:
                    self.status = "offline" if not self.hwnd else "minimized"
            except Exception as e:
                self.status, self.hwnd = f"capture error: {e}", None
            self.last_ms = (time.time() - t0) * 1000
            time.sleep(max(0.0, 1.0 / FPS - (time.time() - t0)))


capture = Capture()


# ------------------------------------------------------------------ dialogue mirror from the local harness
history = []          # recent public lines
viewers = set()       # live WebSockets
peak = 0


def public_line(e):
    if e.get("kind") not in PUBLIC_KINDS:
        return None
    return {"t": e.get("t", ""), "kind": e["kind"], "who": e.get("who"), "text": e.get("text", "")}


async def broadcast(msg):
    data = json.dumps(msg)
    for ws in list(viewers):
        try:
            await ws.send_text(data)
        except Exception:
            viewers.discard(ws)


async def follow_harness():
    """Mirror the harness' live event stream (local only) into public chat lines."""
    global history
    while True:
        try:
            async with httpx.AsyncClient(timeout=None) as c:
                st = (await c.get(f"{HARNESS}/api/state", timeout=5)).json()
                history = [x for x in (public_line(e) for e in st.get("events", [])) if x][-80:]
                await broadcast({"type": "history", "lines": history, "clock": st.get("clock")})
                async with c.stream("GET", f"{HARNESS}/api/stream") as r:
                    async for line in r.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        msg = json.loads(line[6:])
                        if msg.get("kind") == "event":
                            pl = public_line(msg["data"])
                            if pl:
                                history = (history + [pl])[-80:]
                                await broadcast({"type": "line", "line": pl})
                        elif msg.get("kind") == "state":
                            d = msg["data"]
                            await broadcast({"type": "clock", "clock": d.get("clock"),
                                             "rescue_h": d.get("rescue_eta_h") if d.get("rescue_told") else None})
        except Exception:
            await asyncio.sleep(3)          # harness not running yet: retry


async def push_frames():
    """Send the newest frame to every viewer that isn't still busy receiving the previous one (no backlog)."""
    sent = {}
    busy = set()

    async def send(ws, frame):
        try:
            await ws.send_bytes(frame)
        except Exception:
            viewers.discard(ws)
        finally:
            busy.discard(ws)

    last_status = None
    while True:
        await asyncio.sleep(1.0 / FPS / 2)
        if capture.status != last_status:
            last_status = capture.status
            await broadcast({"type": "status", "status": capture.status})
        f, fid = capture.frame, capture.frame_id
        if not f:
            continue
        for ws in list(viewers):
            if sent.get(ws) != fid and ws not in busy:
                sent[ws] = fid
                busy.add(ws)
                asyncio.create_task(send(ws, f))
        for ws in list(sent):
            if ws not in viewers:
                sent.pop(ws, None)


@app.on_event("startup")
async def startup():
    capture.start()
    asyncio.create_task(follow_harness())
    asyncio.create_task(push_frames())


# ------------------------------------------------------------------ routes (all read-only)
@app.get("/")
async def page():
    return FileResponse(os.path.join(HERE, "viewer.html"), headers={"Cache-Control": "no-cache"})


@app.get("/health")
async def health():
    return {"viewers": len(viewers), "peak": peak, "capture": capture.status, "capture_ms": round(capture.last_ms),
            "fps": FPS, "width": WIDTH}


@app.websocket("/live")
async def live(ws: WebSocket):
    global peak
    await ws.accept()
    if len(viewers) >= MAX_VIEWERS:
        await ws.send_text(json.dumps({"type": "full"}))
        await ws.close()
        return
    viewers.add(ws)
    peak = max(peak, len(viewers))
    await ws.send_text(json.dumps({"type": "history", "lines": history}))
    await ws.send_text(json.dumps({"type": "status", "status": capture.status}))
    await broadcast({"type": "viewers", "count": len(viewers)})
    try:
        while True:
            await asyncio.wait_for(ws.receive_text(), timeout=60)     # viewer messages are ignored (keep-alive only)
    except (WebSocketDisconnect, asyncio.TimeoutError, Exception):
        pass
    finally:
        viewers.discard(ws)
        await broadcast({"type": "viewers", "count": len(viewers)})


if __name__ == "__main__":
    print(f"Meridian Drift viewer: http://127.0.0.1:{PORT}  (read-only; publish with start_broadcast)")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
