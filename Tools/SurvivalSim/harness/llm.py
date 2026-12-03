"""Ollama client with a single priority work queue (a local model serves one request at a time)."""
import asyncio
import itertools
import json
import logging
import os
import re
import shutil
import subprocess
import time

import httpx

log = logging.getLogger("llm")

PRIO_CHAT = 0      # someone was spoken to
PRIO_DIRECTOR = 1  # scenario / narration
PRIO_ROUTINE = 2   # regular agent decisions


class OllamaClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.url = cfg["url"].rstrip("/")
        self.queue = asyncio.PriorityQueue()
        self._seq = itertools.count()
        self.busy = False
        self.stats = {"requests": 0, "errors": 0, "last_latency_s": 0.0, "tokens_per_s": 0.0}
        self.client = httpx.AsyncClient(timeout=cfg.get("request_timeout_s", 240))

    # ------------------------------------------------------------------ server lifecycle
    async def ensure_server(self):
        if await self.alive():
            return True
        if not self.cfg.get("start_server_if_down", True):
            return False
        exe = shutil.which("ollama") or os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe")
        env = dict(os.environ)
        env.update(self.cfg.get("server_env", {}))
        log.info("starting ollama serve with %s", self.cfg.get("server_env"))
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen([exe, "serve"], env=env, creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            await asyncio.sleep(1)
            if await self.alive():
                return True
        return False

    async def alive(self):
        try:
            r = await self.client.get(self.url + "/api/version", timeout=3)
            return r.status_code == 200
        except Exception:
            return False

    # ------------------------------------------------------------------ models
    async def list_models(self):
        try:
            r = await self.client.get(self.url + "/api/tags", timeout=5)
            return [{"name": m["name"], "size_gb": round(m.get("size", 0) / 1e9, 1),
                     "params": m.get("details", {}).get("parameter_size", "")} for m in r.json().get("models", [])]
        except Exception:
            return []

    async def switch_model(self, name):
        """Use another installed model from the next request on; unload the old one to free (i)GPU memory."""
        old = self.cfg["model"]
        if name == old:
            return old
        self.cfg["model"] = name
        try:
            await self.client.post(self.url + "/api/generate", json={"model": old, "keep_alive": 0}, timeout=20)
        except Exception as e:
            log.warning("could not unload %s: %s", old, e)
        log.info("model switched %s -> %s", old, name)
        # warm the new model so the first decision isn't slowed by loading
        try:
            await self.client.post(self.url + "/api/generate", json={"model": name, "prompt": "", "keep_alive": self.cfg.get("keep_alive", "60m")}, timeout=300)
        except Exception as e:
            log.warning("warm-up of %s failed: %s", name, e)
        return name

    # ------------------------------------------------------------------ requests
    async def chat_json(self, messages, schema, priority=PRIO_ROUTINE, num_predict=None, temperature=None):
        fut = asyncio.get_running_loop().create_future()
        await self.queue.put((priority, next(self._seq), messages, schema, num_predict, temperature, fut))
        return await fut

    async def worker(self):
        while True:
            prio, _, messages, schema, num_predict, temperature, fut = await self.queue.get()
            self.busy = True
            try:
                fut.set_result(await self._call(messages, schema, num_predict, temperature))
            except Exception as e:  # never let one bad call kill the worker
                self.stats["errors"] += 1
                log.warning("llm call failed: %s", e)
                if not fut.done():
                    fut.set_result(None)
            finally:
                self.busy = False

    async def _call(self, messages, schema, num_predict, temperature):
        opts = dict(self.cfg.get("options", {}))
        if num_predict:
            opts["num_predict"] = num_predict
        if temperature is not None:
            opts["temperature"] = temperature
        body = {"model": self.cfg["model"], "messages": messages, "stream": False, "format": schema,
                "keep_alive": self.cfg.get("keep_alive", "60m"), "options": opts}
        if "think" in self.cfg:
            body["think"] = self.cfg["think"]
        t0 = time.time()
        r = await self.client.post(self.url + "/api/chat", json=body)
        r.raise_for_status()
        data = r.json()
        self.stats["requests"] += 1
        self.stats["last_latency_s"] = round(time.time() - t0, 1)
        if data.get("eval_duration"):
            self.stats["tokens_per_s"] = round(data.get("eval_count", 0) / (data["eval_duration"] / 1e9), 1)
        return parse_json(data.get("message", {}).get("content", ""))


def parse_json(text):
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                return None
    return None
