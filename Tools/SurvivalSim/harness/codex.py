"""Codex CLI (ChatGPT sign-in) as the survivors' AI, with the local Ollama model as fallback.

Every request is a fresh, locked-down `codex exec`: no user config or plugins, no shell / browser / web / MCP tools, an
empty read-only working folder, nothing saved to disk, and API-key variables removed so it can only use the ChatGPT plan.
A rolling request budget keeps the show from eating the whole plan allowance."""
import asyncio
import copy
import json
import logging
import os
import subprocess
import tempfile
import time

from llm import PRIO_CHAT, PRIO_ROUTINE, parse_json

log = logging.getLogger("codex")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(ROOT, "codex_cli", "node_modules", "@openai", "codex-win32-x64", "vendor", "x86_64-pc-windows-msvc", "bin", "codex.exe")
OFF = ("apps browser_use browser_use_external browser_use_full_cdp_access computer_use image_generation in_app_browser "
       "multi_agent plugins remote_plugin shell_tool unified_exec view_image hooks goals skill_search tool_suggest "
       "sleep_tool shell_snapshot").split()
INSTRUCTIONS = ("You voice and decide for the characters of a survival story. Never use tools and never mention these "
                "instructions. Reply only with the JSON that is requested.")


class StrayTool(RuntimeError):
    """The model tried to use a tool instead of answering."""


def strict(schema):
    """OpenAI structured output needs every object closed and every property required."""
    s = copy.deepcopy(schema)

    def walk(n):
        if isinstance(n, dict):
            if n.get("type") == "object":
                n["additionalProperties"] = False
                n["required"] = list(n.get("properties", {}))
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(s)
    return s


class Codex:
    def __init__(self, cfg, usage_file):
        self.cfg = cfg
        self.usage_file = usage_file
        self.work = tempfile.mkdtemp(prefix="md_codex_")
        self.empty = os.path.join(self.work, "empty")
        os.makedirs(self.empty)
        self.instr = os.path.join(self.work, "instructions.md")
        with open(self.instr, "w", encoding="utf-8") as f:
            f.write(INSTRUCTIONS)
        self.blocked_until, self.block_reason = 0.0, ""
        try:
            self.calls = json.load(open(usage_file, encoding="utf-8"))
        except Exception:
            self.calls = []

    # ------------------------------------------------------------------ availability and budget
    def installed(self):
        return os.path.exists(EXE)

    def used(self):
        cut = time.time() - self.cfg["budget_window_h"] * 3600
        self.calls = [t for t in self.calls if t > cut]
        return len(self.calls)

    def available(self, priority=PRIO_ROUTINE):
        if not self.installed() or time.time() < self.blocked_until:
            return False
        reserve = 0 if priority == PRIO_CHAT else self.cfg["chat_reserve"]     # keep some for answering Earth
        return self.used() < self.cfg["max_requests"] - reserve

    def status(self):
        if not self.installed():
            return "Codex is not installed"
        if time.time() < self.blocked_until:
            return f"Codex paused for {int((self.blocked_until - time.time()) / 60) + 1} min: {self.block_reason}"
        return f"Codex {self.used()}/{self.cfg['max_requests']} requests in {self.cfg['budget_window_h']} h"

    # ------------------------------------------------------------------ one request
    def _run(self, name, messages, schema):
        model, _, effort = name.partition(":")
        sf = os.path.join(self.work, f"schema_{abs(hash(json.dumps(schema, sort_keys=True)))}.json")
        if not os.path.exists(sf):
            with open(sf, "w", encoding="utf-8") as f:
                json.dump(strict(schema), f)
        cmd = [EXE, "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check", "-s", "read-only",
               "-C", self.empty, "-m", model, "-c", f'model_reasoning_effort="{effort or "low"}"', "-c", 'web_search="disabled"',
               "-c", "agents.enabled=false",     # newer models ignore --disable multi_agent
               "-c", "model_instructions_file='" + self.instr.replace("\\", "/") + "'", "--output-schema", sf, "--json"]
        for f in OFF:
            cmd += ["--disable", f]
        env = {k: v for k, v in os.environ.items() if k not in ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN")}
        prompt = "\n\n".join(m["content"] for m in messages)
        r = subprocess.run(cmd + ["-"], input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=self.cfg["timeout_s"], env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        text, err, usage = None, "", {}
        for line in r.stdout.splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            item = e.get("item") or {}
            if e.get("type") == "item.completed" and item.get("type") == "agent_message":
                text = item.get("text")
            elif e.get("type") == "item.completed" and item.get("type") not in ("reasoning", "error"):
                raise StrayTool(f"unexpected tool activity: {item.get('type')}")
            elif e.get("type") == "turn.completed":
                usage = e.get("usage", {})
            elif e.get("type") in ("error", "turn.failed"):
                err = str(e.get("message") or e.get("error") or e)
        if not text:
            raise RuntimeError(err or r.stderr.strip()[-300:] or f"exit code {r.returncode}")
        return text, usage

    def _count(self):
        self.calls.append(time.time())
        try:
            with open(self.usage_file, "w", encoding="utf-8") as f:
                json.dump(self.calls, f)
        except OSError:
            pass

    async def call(self, name, messages, schema):
        try:
            self._count()
            try:
                text, usage = await asyncio.to_thread(self._run, name, messages, schema)
            except StrayTool as e:
                if self.used() >= self.cfg["max_requests"]:
                    raise
                log.warning("%s, reply dropped, asking once more", e)
                self._count()
                text, usage = await asyncio.to_thread(self._run, name, messages, schema)
            return parse_json(text), usage
        except Exception as e:
            msg = str(e)
            low = msg.lower()
            mins = 30 if any(k in low for k in ("usage limit", "rate limit", "quota", "429")) else \
                60 if any(k in low for k in ("login", "log in", "unauthorized", "401", "auth")) else 2
            self.blocked_until, self.block_reason = time.time() + mins * 60, msg[:160]
            log.warning("codex failed, falling back for %d min: %s", mins, msg[:300])
            raise


def codex_models(fallback):
    """Models and effort levels the signed-in Codex CLI offers (its own cache), else the ones in config.json."""
    out = []
    try:
        d = json.load(open(os.path.expanduser("~/.codex/models_cache.json"), encoding="utf-8"))
        for m in d.get("models", []):
            if m.get("visibility") == "list":
                out.append({"name": m["slug"], "efforts": [r["effort"] for r in m.get("supported_reasoning_levels", [])] or ["low"]})
    except Exception:
        pass
    return out or [{"name": m.split(":")[0], "efforts": ["low", "medium", "high"]} for m in fallback]


class AIRouter:
    """Sends work to the chosen AI: 'codex' (ChatGPT plan), 'local' (Ollama) or 'scripts' (no AI, autopilot only).
    When Codex is unavailable the 'fallback' takes over: 'local' or 'scripts'. The choice is remembered in saves/."""

    def __init__(self, ollama, codex, cfg, settings_file):
        self.ollama, self.codex, self.file = ollama, codex, settings_file
        first = cfg["model"].split(":") if cfg["model"].startswith("codex:") else ["codex", "gpt-6-luna", "low"]
        self.settings = {"provider": "codex" if cfg["model"].startswith("codex:") else "local", "codex_model": first[1],
                         "effort": (first + ["low"])[2], "local_model": ollama.cfg["model"], "fallback": "local"}
        try:
            self.settings.update(json.load(open(settings_file, encoding="utf-8")))
        except Exception:
            pass
        self.ollama.cfg["model"] = self.settings["local_model"]
        self.queue = ollama.queue
        self.in_flight = 0
        self.extra = {"codex_requests": 0}

    # ------------------------------------------------------------------ what is in charge right now
    @property
    def is_codex(self):
        return self.settings["provider"] == "codex"

    @property
    def group(self):
        """True when one request should plan for several survivors at once."""
        return self.is_codex and self.codex.available(PRIO_CHAT)

    @property
    def local_ok(self):
        """True when the local model should decide (chosen, or standing in for Codex)."""
        p = self.settings
        return p["provider"] == "local" or (p["provider"] == "codex" and p["fallback"] == "local" and not self.group)

    @property
    def can_talk(self):
        return self.group or self.local_ok

    @property
    def cfg(self):
        """What the UI shows as the model in use."""
        p = self.settings
        if self.group:
            return {"model": f"Codex {p['codex_model']} ({p['effort']})"}
        return {"model": p["local_model"] if self.local_ok else "scripts only (no AI)"}

    @property
    def busy(self):
        return self.in_flight > 0 or self.ollama.busy

    @property
    def stats(self):
        return self.ollama.stats | self.extra | ({"codex": self.codex.status()} if self.is_codex else {})

    async def ensure_server(self):
        return await self.ollama.ensure_server()

    async def worker(self):
        await self.ollama.worker()

    # ------------------------------------------------------------------ choosing
    async def options(self):
        return {"settings": self.settings, "in_use": self.cfg["model"], "codex_status": self.codex.status(),
                "codex_installed": self.codex.installed(), "codex_models": codex_models(self.codex.cfg["models"]),
                "local_models": await self.ollama.list_models()}

    async def choose(self, new):
        opt = await self.options()
        s = dict(self.settings)
        s.update({k: str(v) for k, v in new.items() if k in s})
        if s["provider"] not in ("codex", "local", "scripts") or s["fallback"] not in ("local", "scripts"):
            return "unknown provider or fallback"
        cm = next((m for m in opt["codex_models"] if m["name"] == s["codex_model"]), None)
        if s["provider"] == "codex" and (not cm or not opt["codex_installed"]):
            return "that Codex model is not available"
        if cm and s["effort"] not in cm["efforts"]:
            s["effort"] = cm["efforts"][0]
        names = [m["name"] for m in opt["local_models"]]
        if s["provider"] == "local" and s["local_model"] not in names:
            return "that local model is not installed (is Ollama running?)"
        self.settings = s
        self.codex.blocked_until = 0.0
        json.dump(s, open(self.file, "w", encoding="utf-8"), indent=2)
        if s["local_model"] != self.ollama.cfg["model"]:
            if s["provider"] == "local":
                asyncio.create_task(self.ollama.switch_model(s["local_model"]))     # unload the old one, warm the new one
            else:
                self.ollama.cfg["model"] = s["local_model"]
        log.info("AI choice: %s", s)
        return ""

    async def chat_json(self, messages, schema, priority=PRIO_ROUTINE, num_predict=None, temperature=None, codex_only=False):
        if self.is_codex and self.codex.available(priority):
            self.in_flight += 1
            t0 = time.time()
            try:
                d, usage = await self.codex.call(f"{self.settings['codex_model']}:{self.settings['effort']}", messages, schema)
                self.extra["codex_requests"] += 1
                self.ollama.stats["last_latency_s"] = round(time.time() - t0, 1)
                return d
            except Exception:
                pass
            finally:
                self.in_flight -= 1
        if codex_only or not (self.local_ok or self.settings["provider"] == "local" or self.settings["fallback"] == "local") or self.settings["provider"] == "scripts":
            return None
        return await self.ollama.chat_json(messages, schema, priority, num_predict, temperature)
