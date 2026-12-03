"""Simulation core: schedules agent decisions, executes plans through bridge commands, applies survival rules."""
import asyncio
import json
import logging
import math
import os
import random
import time

from llm import PRIO_CHAT, PRIO_ROUTINE
from mind import GROUP_SCHEMA, Mind, REACH, clean_speech, clean_steps, group_messages
from world import World, Survivor, dist

log = logging.getLogger("sim")
MOVE_TIMEOUT_S = 90


class Sim:
    def __init__(self, cfg, catalog, site, llm, voice, save_dir):
        self.cfg, self.catalog, self.llm, self.voice = cfg, catalog, llm, voice
        self.save_dir = save_dir
        self.world = World(cfg, catalog, site)
        self.minds = {}
        self.outbox = []
        self.listeners = []
        self.bridge = {"connected": False, "last_sync": 0.0, "pie": False}
        self.decisions_in_flight = 0
        self.director = None
        self.group_busy, self.last_group = False, 0.0
        self.calls = []          # uplink calls from survivors to Earth
        self._call_id = 0
        w = self.world
        for spec in cfg["agents"]:
            sv = Survivor(spec)
            w.survivors[sv.id] = sv
            self.minds[sv.id] = Mind(spec, w, cfg, cfg["agents"])
        p = cfg["player"]
        pl = Survivor({"id": "player", "name": p["name"], "role": p["role"], "health": 85}, is_player=True)
        w.survivors["player"] = pl
        w.player_id = "player"

    # ------------------------------------------------------------------ outputs
    def cmd(self, **c):
        self.outbox.append(c)

    def publish(self, kind, data):
        for q in list(self.listeners):
            try:
                q.put_nowait({"kind": kind, "data": data})
            except asyncio.QueueFull:
                pass

    def event(self, text, kind="info", who=None, pos=None):
        e = self.world.log(text, kind=kind, who=who, pos=pos)
        self.publish("event", e.to_dict())
        return e

    def speak(self, sid, text, to="", radio=False, wake=True):
        w = self.world
        s = w.survivors[sid]
        text = clean_speech(text)
        if not text:
            return
        if s.is_player:
            return self.earth_says(text, to)
        to_txt = f" (to {to})" if to and to.lower() not in ("everyone", "all", "") else ""
        self.event(f'{s.name}{to_txt}: "{text}"', kind="radio" if radio else "speech", who=sid, pos=s.pos)
        self.cmd(op="say", agent=sid, text=text, dur=min(12, 3 + len(text) / 14))
        self.voice.say(sid, text)
        r = w.cfg["sim"]["hearing_radius_m"]
        hearers = [m for m in self.minds.values() if m.id != sid and w.survivors[m.id].alive and
                   (radio or dist(w.survivors[m.id].pos, s.pos) <= r)]
        named = [m for m in hearers if m.spec["name"].split()[0].lower() in text.lower() or
                 (to and to.lower() in (m.spec["name"].lower(), m.spec["name"].split()[0].lower()))]
        if named:
            responders = named[:2]
        elif to.lower() in ("everyone", "all"):
            responders = sorted(hearers, key=lambda m: dist(w.survivors[m.id].pos, s.pos))[:1]
        else:
            responders = []
        if wake:
            self._wake(responders, f'{s.name}: "{text}"')

    def earth_says(self, text, to=""):
        """Mission Control transmits over the QLink relay; every survivor hears it on the suit radio."""
        w = self.world
        name = w.survivors["player"].name
        self.event(f'{name} (Earth): "{text}"', kind="radio", who="player")
        self.cmd(op="notify", text=f"EARTH UPLINK - {name}: {text}", color="#8fd3ff", dur=12)
        if w.rescue_eta is not None:
            w.rescue_told = True
        alive = [m for m in self.minds.values() if w.survivors[m.id].alive]
        named = [m for m in alive if m.spec["name"].split()[0].lower() in text.lower() or (to and to.lower() in m.spec["name"].lower())]
        pending = [c for c in self.calls if not c["answered"]]
        callers = [self.minds[c["who"]] for c in reversed(pending) if c["who"] in self.minds]
        wf = w.places["wreck_front"]["pos"]
        responders = named or callers[:1] or sorted(alive, key=lambda m: dist(w.survivors[m.id].pos, wf))[:1]
        for c in pending:
            if not named or c["who"] in [m.id for m in named]:
                c["answered"] = True
        uniq = []
        for m in responders:
            if m not in uniq:
                uniq.append(m)
        self._wake(uniq[:2], f'{name} (Earth, over the radio): "{text}"')
        self.publish("calls", self.calls[-30:])

    def _wake(self, responders, line):
        for m in responders:
            m.heard.append(line)
            m.heard = m.heard[-3:]
            m.urgent = True
            m.next_decision = 0
            if m.plan and m.plan[0]["op"] in ("rest", "follow", "explore", "idle"):
                m.plan = []

    def humanize(self, text):
        """Replace internal ids (wreck_front, water_jug_1, distress_beacon) with words people would say."""
        w = self.world
        names = {"wreck_front": "the cockpit", "wreck_rear": "the rear hull", "debris_field": "the debris field",
                 "lake_shore": "the lake shore", "grove": "the grove", "cliffs": "the cliffs"}
        for k, v in names.items():
            text = text.replace(k, v)
        for iid, it in w.items.items():
            if iid in text:
                text = text.replace(iid, "the " + it.label.replace(" (opened)", ""))
        for k in w.projects:
            text = text.replace(k, k.replace("_", " "))
        return text

    def set_rescue(self, hours, announce=False):
        w = self.world
        w.rescue_eta = w.minutes + float(hours) * 60.0
        if announce:
            self.earth_says(f"Meridian Drift, this is Earth. A rescue ship is on its way. Estimated landing in {float(hours):.0f} hours. "
                            "Hold on, conserve water and stay together.")

    # ------------------------------------------------------------------ bridge
    def on_bridge_sync(self, payload):
        w = self.world
        # an idle editor can sit next to a running standalone game: ignore its "not playing" syncs
        if not payload.get("pie") and time.time() - self.bridge.get("last_play_sync", 0) < 3:
            return {"commands": [], "hour": w.hour()}
        if payload.get("pie"):
            self.bridge["last_play_sync"] = time.time()
        self.bridge.update(connected=True, last_sync=time.time(), pie=payload.get("pie", False))
        if not payload.get("pie"):
            return {"commands": [], "hour": w.hour()}
        # the operator is Earth Mission Control: no body in the world (the drone camera is not a survivor)
        w.survivors["player"].spawned = False
        seen_agents = set()
        for a in payload.get("agents", []):
            sv = w.survivors.get(a["id"])
            if sv:
                sv.pos = tuple(c / 100.0 for c in a["pos"])
                sv.spawned = True
                seen_agents.add(a["id"])
        # positions come from Unreal; ownership/existence stay authoritative here (avoids races with queued commands)
        for it in payload.get("items", []):
            new = it["id"] not in w.items
            item = w.ensure_item(it["id"], it["type"])
            if item and item.exists:
                item.pos = tuple(c / 100.0 for c in it["pos"])
            elif item and new:
                item.exists = True
        for n in payload.get("nodes", []):
            info = self.catalog.get("nodes", {}).get(n["type"])
            if info:
                cur = w.nodes.setdefault(n["id"], {"id": n["id"], "type": n["type"], "amount": info["amount"], "regrow": 0.0})
                cur["pos"] = (n["pos"][0] / 100.0, n["pos"][1] / 100.0)
        if payload.get("session") != self.bridge.get("session"):
            self.bridge["session"] = payload.get("session")
            self.reconcile(payload)
        for r in payload.get("results", []):
            self.on_result(r)
        # spawn any survivors the bridge doesn't have yet (fresh PIE session)
        for spec in self.cfg["agents"]:
            sv = w.survivors[spec["id"]]
            if spec["id"] not in seen_agents and sv.alive and not payload.get("spawning", {}).get(spec["id"]):
                x, y = (sv.pos[0], sv.pos[1]) if sv.spawned and any(sv.pos) else w.site_local_to_world(*spec["start_local"])
                self.cmd(op="spawn_agent", agent=spec["id"], name=spec["name"], mesh=spec["mesh"], variant=spec.get("variant", 1), x=x * 100, y=y * 100)
                for iid in sv.carrying:
                    self.cmd(op="attach", agent=spec["id"], item=iid)
        out, self.outbox = self.outbox, []
        hud = {"clock": w.clock_text()[0], "rescue_h": w.rescue_hours_left(),
               "calls_waiting": sum(1 for c in self.calls if not c["answered"])}
        return {"commands": out, "hour": w.hour(), "clock": w.clock_text()[0], "hud": hud}

    def reconcile(self, payload):
        """A new Play session starts from the level's original props: re-apply what the story already changed."""
        w = self.world
        in_level = {it["id"] for it in payload.get("items", [])}
        for it in w.items.values():
            if not it.exists and it.id in in_level:
                self.cmd(op="destroy_item", item=it.id)
            elif it.exists and it.id not in in_level and it.type != "fire_pit":
                self.cmd(op="spawn_item", item=it.id, type=it.type, x=it.pos[0] * 100, y=it.pos[1] * 100)
            elif it.exists and not it.held_by and it.id in in_level:
                self.cmd(op="place_item", item=it.id, x=it.pos[0] * 100, y=it.pos[1] * 100)
            if it.exists and it.on:
                self.cmd(op="light", item=it.id, on=True)
        for n in w.nodes.values():
            if n["amount"] <= 0:
                self.cmd(op="node", node=n["id"], state="gone", instant=True)
        for pk in w.projects:
            self.send_build(pk, instant=True)
        for sv in w.survivors.values():
            if sv.pack and sv.alive:
                self.send_pack(sv)
        for m in self.minds.values():
            m.plan = []
        if self.world.events:
            self.event("(play session resumed)", kind="system")

    def on_result(self, r):
        m = self.minds.get(r.get("agent"))
        if not m or not m.plan:
            return
        step = m.plan[0]
        if step["op"] in ("move", "move_actor", "explore") and r.get("op") == "move":
            if r.get("status") == "arrived":
                m.plan.pop(0)
                if step.get("final"):
                    m.last_result = f"you reached {step.get('label', 'your destination')}."
                    self.world.survivors[m.id].activity = "standing"
            else:
                m.plan = []
                m.last_result = f"you could not get to {step.get('label', 'there')} ({r.get('status')})."
                self.world.survivors[m.id].activity = "standing"

    # ------------------------------------------------------------------ decisions -> plans
    def apply_decision(self, m, d, wake=True):
        w = self.world
        s = w.survivors[m.id]
        if d.get("remember"):
            note = clean_speech(d["remember"])[:120]
            if note and note not in m.notes:
                m.notes.append(note)
                m.notes = m.notes[-10:]
        if d.get("thought"):
            self.publish("thought", {"who": m.id, "text": d["thought"]})
        act, tgt = d["action"], d.get("target", "")
        d["say"] = self.humanize(d.get("say", ""))
        to_earth = ((d.get("to") or "").lower() in ("earth", "mission control", "control", "houston") or act == "call_earth"
                    or d.get("say", "").lower().startswith(("earth", "mission control", "houston")))
        if d.get("say") and not to_earth:
            self.speak(m.id, d["say"], d.get("to", ""), wake=wake)
        if to_earth and d.get("say"):
            plan = []
            if dist(s.pos, w.places["wreck_front"]["pos"]) > w.cfg["sim"].get("call_range_m", 9):
                plan.append({"op": "move", "pos": w.places["wreck_front"]["pos"], "label": "the cockpit comms console"})
            plan.append({"op": "call", "text": d["say"]})
            m.plan = plan
            self.publish("plan", {"who": m.id, "action": "call_earth", "target": "Earth"})
            return
        kind, obj = m.resolve_target(tgt)
        to_kind, to_obj = m.resolve_target(d.get("to", "")) if d.get("to") else (None, None)
        plan = []

        def go(pos, label, final=False):
            plan.append({"op": "move", "pos": pos, "label": label, "final": final})

        if act == "move_to":
            if kind == "place":
                go(w.places[obj]["pos"], w.places[obj]["label"], True)
            elif kind == "item":
                go(obj.pos[:2], obj.label, True)
            elif kind == "person":
                plan.append({"op": "move_actor", "target": obj.id, "label": obj.name, "final": True})
            else:
                m.last_result = f"you wanted to go to '{tgt}' but you don't know where that is."
        elif act in ("pick_up", "open", "use", "switch_off", "drop", "give"):
            if kind != "item":
                m.last_result = f"you looked for '{tgt}' but couldn't find it."
            else:
                if obj.held_by != m.id and act != "drop":
                    go(obj.pos[:2], obj.label)
                # fix the intent now: someone else may flip the same switch while this person walks over
                want = False if act == "switch_off" else (True if not wake else not obj.on)
                step = {"op": "use" if act == "switch_off" else act, "item": obj.id, "want": want}
                if act in ("give", "use") and to_kind == "person":
                    step["to"] = to_obj.id
                    if act == "give" or to_obj.id != m.id:
                        plan.append({"op": "move_actor", "target": to_obj.id, "label": to_obj.name})
                plan.append(step)
        elif act == "work_on":
            pk = obj if kind == "project" else None
            if not pk:
                m.last_result = f"there is no project called '{tgt}'. Projects: {', '.join(w.projects)}."
            elif w.projects[pk]["done"]:
                m.last_result = f"the {pk.replace('_', ' ')} is already finished."
            else:
                plan += self.build_plan(m, s, pk)
        elif act == "gather":
            low = (tgt or "").lower()
            res = next((r for r, keys in (("stone", ("stone", "rock", "boulder")), ("scrap", ("scrap", "metal", "hull", "plate", "panel")),
                                          ("fiber", ("fiber", "fibre", "plant", "vine")), ("food", ("food", "pod", "fruit", "eat", "berr")))
                        if any(k in low for k in keys)), "wood")
            node = w.nearest_node(s.pos, "fiber" if res == "food" else res)
            if node:
                m.plan = self.harvest_plan(m, s, node, food=res == "food")
                self.publish("plan", {"who": m.id, "action": act, "target": tgt})
                return
            what = "food" if res == "food" else "wood"
            places = self.GATHER[what][1]
            if not any(dist(s.pos, w.places[p]["pos"]) <= 35 for p in places):
                near = min(places, key=lambda p: dist(s.pos, w.places[p]["pos"]))
                go(w.places[near]["pos"], w.places[near]["label"])
            plan.append({"op": "gather", "what": what})
        elif act == "drink_lake":
            go(w.places["lake_shore"]["pos"], "the lake shore")
            plan.append({"op": "drink_lake"})
        elif act == "rest":
            plan.append({"op": "rest", "secs": 45})
        elif act == "follow" and kind == "person":
            plan.append({"op": "follow", "target": obj.id, "label": obj.name, "secs": 40})
        elif act == "explore":
            if kind == "place":
                go(w.places[obj]["pos"], w.places[obj]["label"], True)
            else:
                ang = random.uniform(0, 2 * math.pi)
                r = random.uniform(40, 110)
                go((s.pos[0] + math.cos(ang) * r, s.pos[1] + math.sin(ang) * r), "the surrounding area", True)
        else:
            plan.append({"op": "idle", "secs": 4 if m.steps else 12})
        m.plan = plan
        if plan:
            self.publish("plan", {"who": m.id, "action": act, "target": tgt})

    # ------------------------------------------------------------------ step execution
    def run_steps(self):
        w = self.world
        now = time.time()
        for m in self.minds.values():
            s = w.survivors[m.id]
            if not s.alive or not s.spawned or not m.plan:
                continue
            st = m.plan[0]
            if not st.get("started"):
                st["started"] = now
                self.start_step(m, s, st)
                continue
            op = st["op"]
            if op in ("move", "move_actor") and now - st["started"] > st.get("timeout", MOVE_TIMEOUT_S):
                m.plan = []
                m.last_result = f"you gave up walking to {st.get('label')} (took too long)."
                self.cmd(op="stop", agent=m.id)
                s.activity = "standing"
            elif op in ("rest", "idle", "follow", "work_wait", "swing") and now - st["started"] > st.get("secs", 10):
                m.plan.pop(0)
                if op == "follow":
                    self.cmd(op="stop", agent=m.id)
                s.activity = "standing"

    def start_step(self, m, s, st):
        w = self.world
        op = st["op"]
        if op == "move":
            s.activity = f"walking to {st['label']}"
            st["timeout"] = max(MOVE_TIMEOUT_S, dist(s.pos, st["pos"]) / 1.2 + 30)   # long walks need more time
            self.cmd(op="move", agent=m.id, x=st["pos"][0] * 100, y=st["pos"][1] * 100)
        elif op == "move_actor":
            tgt = w.survivors[st["target"]]
            if dist(tgt.pos, s.pos) <= REACH:
                m.plan.pop(0)
                return
            s.activity = f"walking to {st['label']}"
            self.cmd(op="move_actor", agent=m.id, target=st["target"], accept=200)
        elif op == "follow":
            s.activity = f"following {st['label']}"
            self.cmd(op="follow", agent=m.id, target=st["target"])
        elif op == "rest":
            s.activity = "resting"
            self.cmd(op="status", agent=m.id, text="resting")
        elif op == "idle":
            s.activity = "standing"
        elif op == "swing":
            n, pk = w.nodes.get(st.get("node")), st.get("project")
            if n and n["amount"] <= 0:
                m.plan = []
                m.last_result = "someone else finished that one first."
                return
            s.activity = f"working on the {pk.replace('_', ' ')}" if pk else f"harvesting a {w.catalog['nodes'][n['type']]['label']}"
            tgt = n["pos"] if n else w.projects[pk]["where"]
            self.cmd(op="swing", agent=m.id, x=tgt[0] * 100, y=tgt[1] * 100, secs=st["secs"], node=st.get("node"))
            self.cmd(op="status", agent=m.id, text=s.activity)
        elif op == "work_wait":
            pass
        else:
            m.plan.pop(0)
            m.last_result = self.instant(m, s, st)
            self.publish("result", {"who": m.id, "text": m.last_result})

    def instant(self, m, s, st):
        """Resolve an instant action (pick_up/drop/give/use/open/work/drink_lake). Returns a result sentence."""
        w = self.world
        op = st["op"]
        if op == "drink_lake":
            if dist(s.pos, w.places["lake_shore"]["pos"]) > 30:
                return "you are not at the lake shore."
            s.thirst = max(0, s.thirst - 45)
            safe = w.projects["water_still"]["done"]
            if not safe and random.random() < w.cfg["sim"]["lake_sickness_chance"]:
                s.sick = 6.0
                s.morale -= 8
                self.event(f"{s.name} drinks straight from the lake and soon feels nauseous.", who=s.id, pos=s.pos)
                return "you drank lake water; your stomach is cramping now."
            self.event(f"{s.name} drinks from the lake.", who=s.id, pos=s.pos)
            return "you drank lake water. It tasted metallic but you feel better."
        if op == "call":
            if dist(s.pos, w.places["wreck_front"]["pos"]) > w.cfg["sim"].get("call_range_m", 9) + 4:
                return "you are not at the cockpit comms console."
            text = clean_speech(st["text"])
            waiting = [c for c in self.calls if c["who"] == s.id and not c["answered"]]
            if waiting and time.time() - waiting[-1].get("real_t", 0) < 240:
                return ("the console still shows your last message waiting for Earth's reply; they will answer when they can. "
                        "Get on with surviving meanwhile.")
            self._call_id += 1
            call = {"id": self._call_id, "who": s.id, "name": s.name, "text": text, "t": w.clock_text()[0], "answered": False,
                    "real_t": time.time()}
            self.calls.append(call)
            w.flags.add("earth_contacted")
            self.event(f'{s.name} -> Earth: "{text}"', kind="uplink", who=s.id, pos=s.pos)
            self.cmd(op="say", agent=s.id, text=text, dur=min(12, 3 + len(text) / 14), nolog=True)
            self.cmd(op="notify", text=f"INCOMING UPLINK - {s.name}: {text}", color="#ffd27f", dur=12)
            self.cmd(op="focus", agent=s.id)
            self.voice.say(s.id, text)
            self.publish("calls", self.calls[-30:])
            return "you sent your message to Earth over the QLink relay. Replies come over the suit radio."
        if op == "work":
            pk = st["project"]
            pr = w.projects[pk]
            if pr["done"]:
                return f"the {pk} is already finished."
            missing = [f"{n} {r}" for r, n in w.missing_cost(pk).items()] + w.missing_tools(pk, s)
            if missing:
                return f"you can't work on the {pk.replace('_', ' ')} yet: you need {', '.join(missing)} within 10 m of the work site."
            if not pr["where"]:
                pr["where"] = (s.pos[0], s.pos[1])
            pr["progress"] += 1
            s.fatigue = min(100, s.fatigue + 4)
            self.send_build(pk)
            s.activity = f"working on the {pk.replace('_', ' ')}"
            if pr["progress"] < pr["work"]:
                m.plan[:0] = [{"op": "swing", "project": pk, "secs": 9}, {"op": "work", "project": pk}] if len(m.plan) < 3 and s.fatigue < 85 else []
            self.cmd(op="status", agent=m.id, text=f"working: {pk.replace('_', ' ')} {pr['progress']}/{pr['work']}")
            self.event(f"{s.name} works on the {pk.replace('_', ' ')} ({pr['progress']}/{pr['work']}).", who=s.id, pos=s.pos)
            if pr["progress"] >= pr["work"]:
                pr["done"] = True
                self.project_done(pk, s)
            return f"you made progress on the {pk.replace('_', ' ')} ({pr['progress']}/{pr['work']})."
        if op == "gather":
            return self.gather(m, s, st)
        if op == "harvest":
            return self.harvest(m, s, st)
        if op == "deposit":
            return self.deposit(m, s, st)
        it = w.items.get(st["item"])
        if not it or not it.exists:
            return "the item is gone."
        if op == "pick_up":
            if it.held_by == s.id:
                return f"you already hold the {it.label}."
            if not it.carry:
                return f"the {it.label} is far too heavy to carry."
            got, why = w.item_at(s, it.id, REACH)
            if not got:
                return f"you couldn't pick up the {it.label}: {why}."
            if len(s.carrying) >= 2:
                return "your hands are full; drop or give something first."
            it.held_by = s.id
            s.carrying.append(it.id)
            self.cmd(op="attach", agent=s.id, item=it.id)
            self.event(f"{s.name} picks up the {it.label}.", who=s.id, pos=s.pos)
            return f"you picked up the {it.label}."
        if op == "drop":
            if it.held_by != s.id:
                return f"you aren't holding the {it.label}."
            it.held_by = None
            s.carrying.remove(it.id)
            self.cmd(op="detach", agent=s.id, item=it.id)
            self.event(f"{s.name} puts down the {it.label}.", who=s.id, pos=s.pos)
            return f"you put down the {it.label}."
        if op == "give":
            other = w.survivors.get(st.get("to"))
            if it.held_by != s.id:
                got, why = w.item_at(s, it.id, REACH)
                if not got or not it.carry:
                    return f"you can't hand over the {it.label}: {why or 'too heavy'}."
            if not other or dist(other.pos, s.pos) > 5:
                return "they are not close enough to hand it over."
            if it.id in s.carrying:
                s.carrying.remove(it.id)
            it.held_by = other.id
            other.carrying.append(it.id)
            self.cmd(op="transfer", item=it.id, to=other.id)
            self.event(f"{s.name} hands the {it.label} to {other.name}.", who=s.id, pos=s.pos)
            return f"you gave the {it.label} to {other.name}."
        if op == "open":
            got, why = w.item_at(s, it.id, REACH + 1.5)
            if not got:
                return f"you couldn't open the {it.label}: {why}."
            if not it.contains:
                return f"the {it.label} is empty."
            names = []
            for k, typ in enumerate(it.contains):
                iid = w.new_item_id(typ)
                ni = w.ensure_item(iid, typ)
                ang = k * 1.3 + random.random()
                ni.pos = (it.pos[0] + math.cos(ang) * 1.4, it.pos[1] + math.sin(ang) * 1.4, it.pos[2])
                self.cmd(op="spawn_item", item=iid, type=typ, x=ni.pos[0] * 100, y=ni.pos[1] * 100)
                names.append(ni.label)
            it.contains = []
            it.label = it.label + " (opened)"
            self.event(f"{s.name} forces open the {it.label.replace(' (opened)', '')}: {', '.join(names)}.", who=s.id, pos=s.pos)
            return f"you opened it and found: {', '.join(names)}."
        if op == "use":
            got, why = w.item_at(s, it.id, REACH + (1.5 if not it.carry else 0))
            if not got:
                return f"you couldn't use the {it.label}: {why}."
            info = w.catalog["items"][it.type]
            if "power" in info or "light" in info:
                return self.switch(s, it, info, st.get("want"))
            target = w.survivors.get(st.get("to")) or s
            fx = w.catalog["items"][it.type].get("effects", {})
            if not fx:
                return f"the {it.label} doesn't help on its own; it's for projects."
            if it.uses == 0:
                return f"the {it.label} is empty."
            cooked = False
            if "hunger" in fx:
                fire = any(o.exists and o.type == "fire_pit" and dist(o.pos, s.pos) < 8 for o in w.items.values())
                pot = any(o.exists and o.type == "cooking_pot" and (o.held_by == s.id or (not o.held_by and dist(o.pos, s.pos) < 8))
                          for o in w.items.values())
                cooked = fire and pot
            for k, v in fx.items():
                v = v * 1.3 if cooked and k == "hunger" else v
                setattr(target, k, max(0.0, min(100.0, getattr(target, k) + v)))
            if cooked:
                target.morale = min(100.0, target.morale + 4)
            elif info.get("raw_sick_chance") and random.random() < info["raw_sick_chance"]:
                target.sick = max(target.sick, 4.0)
                self.event(f"{target.name} eats the {it.label} raw and soon feels queasy.", who=s.id, pos=s.pos)
            if it.type == "medkit" and target.injury:
                target.injury = target.injury + " (treated)" if "treated" not in target.injury else target.injury
            if it.uses > 0:
                it.uses -= 1
            verb = {"water_jug": "drinks from", "water_can": "drinks from", "ration_can": "eats from", "food_pack": "eats from",
                    "tree_pod": "eats",
                    **({"food_pack": "cooks and eats from", "tree_pod": "cooks and eats", "ration_can": "heats and eats from"} if cooked else {}),
                    "medkit": "uses", "flashlight": "switches on", "suitcase": "goes through"}.get(it.type, "uses")
            on = f" on {target.name}" if target is not s else ""
            self.event(f"{s.name} {verb} the {it.label}{on}.", who=s.id, pos=s.pos)
            if it.uses == 0:
                if it.id in s.carrying:
                    s.carrying.remove(it.id)
                it.exists = False
                self.cmd(op="destroy_item", item=it.id)
                return f"you used up the {it.label}."
            return f"you used the {it.label}{on}."
        return "nothing happened."

    def switch(self, s, it, info, want=None):
        """Switch a light, power cell or generator on/off (the 'use' action on those items)."""
        w = self.world
        if want is not None and want == it.on:
            return f"the {it.label} is already {'on' if it.on else 'off'}."
        if it.on:
            w.set_on(it, False)
            self.event(f"{s.name} switches off the {it.label}.", who=s.id, pos=s.pos)
            return f"you switched off the {it.label}."
        pw, li = info.get("power"), info.get("light")
        if pw and pw["kind"] == "fuel" and it.charge <= 0:
            fuel = next((o for o in w.items.values() if o.exists and o.type == "fuel_can" and o.uses != 0 and
                         (o.held_by == s.id or (not o.held_by and dist(o.pos, it.pos) <= 5))), None)
            if not fuel:
                return f"the {it.label} has no fuel. Bring a fuel canister next to it (or hold one) and try again."
            fuel.uses -= 1
            it.charge += pw["hours_per_fuel"]
            self.event(f"{s.name} pours fuel into the {it.label}.", who=s.id, pos=s.pos)
            if fuel.uses == 0:
                if fuel.id in s.carrying:
                    s.carrying.remove(fuel.id)
                fuel.exists = False
                self.cmd(op="destroy_item", item=fuel.id)
        if pw and it.charge <= 0:
            return f"the {it.label} is drained flat. Put it within 15 m of a running generator to recharge."
        if li and li.get("needs_power"):
            if not w.powered(it):
                return (f"the {it.label} has no power: start the generator (with fuel) or switch on a power cell "
                        f"within 15 m of it first.")
        elif li and it.charge <= 0:
            return f"the {it.label}'s battery is empty."
        w.set_on(it, True)
        if pw:
            self.event(f"{s.name} starts the {it.label}" + (": it coughs and settles into a steady roar." if pw["kind"] == "fuel" else "."),
                       who=s.id, pos=s.pos)
            return f"the {it.label} is on ({it.charge:.0f} h left). Lights within 15 m of it can now be switched on."
        self.event(f"{s.name} switches on the {it.label}; warm light spills over the ground.", who=s.id, pos=s.pos)
        return f"you switched on the {it.label}."

    GATHER = {"wood": ("firewood", ("grove", "debris_field")), "food": ("tree_pod", ("lake_shore", "grove"))}

    def gather(self, m, s, st):
        w = self.world
        typ, places = self.GATHER[st["what"]]
        if not any(dist(s.pos, w.places[p]["pos"]) <= 35 for p in places):
            return f"there is nothing like that to gather here; try {' or '.join(places)}."
        n = 2 if st["what"] == "food" else 1
        names = []
        for k in range(n):
            iid = w.new_item_id(typ)
            ni = w.ensure_item(iid, typ)
            ang = random.uniform(0, 2 * math.pi)
            ni.pos = (s.pos[0] + math.cos(ang) * 1.5, s.pos[1] + math.sin(ang) * 1.5, s.pos[2])
            self.cmd(op="spawn_item", item=iid, type=typ, x=ni.pos[0] * 100, y=ni.pos[1] * 100)
            names.append(iid)
        s.fatigue = min(100, s.fatigue + 5)
        m.plan.insert(0, {"op": "work_wait", "secs": 15})
        s.activity = "gathering"
        label = w.catalog["items"][typ]["label"]
        self.event(f"{s.name} gathers {label} ({', '.join(names)}).", who=s.id, pos=s.pos)
        return f"you gathered {label}: {', '.join(names)} lie at your feet; pick them up to carry them."

    # ------------------------------------------------------------------ harvesting and building
    def send_build(self, pk, instant=False):
        w = self.world
        pr = w.projects[pk]
        self.cmd(op="build", project=pk, frac=w.build_frac(pk), done=pr["done"], stock={} if pr["done"] else pr.get("stock", {}),
                 cost=w.catalog["projects"][pk].get("cost", {}), instant=instant)

    def send_pack(self, s):
        res = max(s.pack, key=s.pack.get) if s.pack else ""
        self.cmd(op="pack", agent=s.id, res=res)

    def harvest_plan(self, m, s, node, food=False, rounds=2):
        info = self.catalog["nodes"][node["type"]]
        tool = info.get("tool")
        has = tool and any(i.exists and i.type == tool and (i.held_by == s.id or (not i.held_by and dist(i.pos, node["pos"]) < 60))
                           for i in self.world.items.values())
        secs = info["secs"] * (1.0 if has or not tool else 1.6)       # slower by hand
        plan = [{"op": "move", "pos": self.beside(s, node["pos"], 1.9), "label": f"the {info['label']}", "final": False}]
        for _ in range(rounds):
            plan += [{"op": "swing", "node": node["id"], "secs": secs}, {"op": "harvest", "node": node["id"], "food": food}]
        return plan

    def beside(self, s, pos, r):
        d = max(dist(s.pos, pos), 0.01)
        return (pos[0] + (s.pos[0] - pos[0]) / d * r, pos[1] + (s.pos[1] - pos[1]) / d * r)

    def site_spot(self, pk, s):
        if pk == "shelter" and "shelter_front" in self.world.site:
            return tuple(self.world.site["shelter_front"])
        return self.beside(s, self.world.projects[pk]["where"], 2.8)

    def build_plan(self, m, s, pk):
        """Next useful trip for a project: deliver what is carried, fetch missing material, bring missing tools, or build."""
        w = self.world
        if not w.projects[pk]["where"]:
            w.projects[pk]["where"] = tuple(s.pos[:2])
        site = {"op": "move", "pos": self.site_spot(pk, s), "label": f"the {pk.replace('_', ' ')} site", "final": False}
        miss = w.missing_cost(pk)
        if any(r in miss for r in s.pack):
            return [site, {"op": "deposit", "project": pk}]
        others = [x.plan[0].get("node") for x in self.minds.values() if x is not m and x.plan]
        coming = lambda r: sum(x.pack.get(r, 0) for x in w.survivors.values() if x.id != s.id and x.alive)
        for r in sorted(miss, key=lambda k: -(miss[k] - coming(k))):
            n = w.nearest_node(w.projects[pk]["where"], r)
            if n:
                alt = [x for x in w.nodes.values() if x["amount"] > 0 and x["id"] not in others and
                       w.catalog["nodes"][x["type"]]["gives"] == r and dist(x["pos"], n["pos"]) < 60]
                n = min(alt, key=lambda x: dist(x["pos"], s.pos)) if alt else n
                return self.harvest_plan(m, s, n) + [dict(site), {"op": "deposit", "project": pk}]
        if miss:
            m.last_result = "there is nothing left nearby to gather for that: " + ", ".join(miss)
            return []
        for t in w.missing_tools(pk, s):
            opts = [i for i in w.items.values() if i.exists and i.type == t and not i.held_by and i.carry]
            if not opts:
                m.last_result = f"the {pk.replace('_', ' ')} needs a {t.replace('_', ' ')} at the site and none is free."
                return []
            it = min(opts, key=lambda i: dist(i.pos, s.pos))
            plan = []
            if len(s.carrying) >= 2:
                plan.append({"op": "drop", "item": s.carrying[0]})
            return plan + [{"op": "move", "pos": it.pos[:2], "label": it.label, "final": False}, {"op": "pick_up", "item": it.id},
                           dict(site), {"op": "drop", "item": it.id}]
        return [site, {"op": "swing", "project": pk, "secs": 9}, {"op": "work", "project": pk}]

    def harvest(self, m, s, st):
        w = self.world
        n = w.nodes.get(st["node"])
        if not n or n["amount"] <= 0:
            return "there is nothing left to take there."
        if dist(n["pos"], s.pos) > 5.5:
            return "you are not close enough to it."
        info = self.catalog["nodes"][n["type"]]
        r, k = info["gives"], min(info["per"], n["amount"])
        n["amount"] -= k
        s.fatigue = min(100, s.fatigue + 2.5)
        if n["type"] == "bush" and (st.get("food") or random.random() < 0.5):
            iid = w.new_item_id("tree_pod")
            ni = w.ensure_item(iid, "tree_pod")
            ni.pos = (s.pos[0] + random.uniform(-0.8, 0.8), s.pos[1] + random.uniform(-0.8, 0.8), s.pos[2])
            self.cmd(op="spawn_item", item=iid, type="tree_pod", x=ni.pos[0] * 100, y=ni.pos[1] * 100)
        s.pack[r] = min(6, s.pack.get(r, 0) + k)
        self.send_pack(s)
        self.event(f"{s.name} {info['verb']} the {info['label']} (+{k} {self.catalog['resources'][r]}).", who=s.id, pos=s.pos)
        if n["amount"] <= 0:
            n["regrow"] = w.minutes + 30 * 60
            self.cmd(op="node", node=n["id"], state="gone", x=s.pos[0] * 100, y=s.pos[1] * 100)
            self.event(f"The {info['label']} {info['gone']}.", pos=n["pos"])
        return f"you now carry {', '.join(f'{v} {q}' for q, v in s.pack.items())}."

    def deposit(self, m, s, st):
        w = self.world
        pk = st["project"]
        pr, miss = w.projects[pk], w.missing_cost(pk)
        if pr["where"] and dist(pr["where"], s.pos) > 9:
            return f"you are not at the {pk.replace('_', ' ')} site."
        given = []
        for r in list(s.pack):
            k = min(s.pack[r], miss.get(r, 0))
            if k:
                pr["stock"][r] = pr["stock"].get(r, 0) + k
                s.pack[r] -= k
                given.append(f"{k} {w.catalog['resources'][r]}")
            if s.pack[r] <= 0:
                del s.pack[r]
        self.send_pack(s)
        self.send_build(pk)
        if not given:
            return f"the {pk.replace('_', ' ')} doesn't need what you carry."
        self.event(f"{s.name} delivers {', '.join(given)} for the {pk.replace('_', ' ')}.", who=s.id, pos=s.pos)
        left = w.missing_cost(pk)
        return f"you delivered {', '.join(given)}; " + ("still missing " + ", ".join(f"{n} {r}" for r, n in left.items()) if left else "all materials are there, now build it") + "."

    def regrow(self):
        w = self.world
        for n in w.nodes.values():
            if n["amount"] <= 0 and n["regrow"] and w.minutes >= n["regrow"]:
                n["amount"], n["regrow"] = self.catalog["nodes"][n["type"]]["amount"], 0.0
                self.cmd(op="node", node=n["id"], state="back")

    def project_done(self, pk, s):
        w = self.world
        pr = w.projects[pk]
        self.send_build(pk)
        if pk == "camp":
            iid = w.new_item_id("fire_pit")
            fp = w.ensure_item(iid, "fire_pit")
            fp.pos = (pr["where"][0], pr["where"][1], s.pos[2])
            w.flags.add("camp")      # the fire itself is the level's camp structure; this item marks its warmth
            self.event("The camp is set up: a ring of stones with a crackling fire, wreck panels as a windbreak.", kind="global")
        elif pk == "distress_beacon":
            w.flags.add("beacon")
            self.event("The repaired transceiver hums to life on generator power. The distress call is going out on every band.", kind="global")
            self.cmd(op="notify", text="DISTRESS BEACON ONLINE", color="#ffcc66", dur=10)
        elif pk == "shelter":
            w.flags.add("shelter")
            self.event("The shelter stands: hull panels lashed to cut poles, roofed with branches. Out of the wind at last.", kind="global")
        elif pk == "food_plot":
            w.flags.add("food_plot")
            w.plot_harvest = w.minutes + 12 * 60
            self.event("Tree pods are planted in dug, watered soil. With luck they will bear in half a day.", kind="global")
        elif pk == "water_still":
            w.flags.add("purifier")
            self.event("The propane burner rig boils lake water clean. Drinking water is no longer a death sentence.", kind="global")
        for sv in w.survivors.values():
            sv.morale = min(100, sv.morale + 12)

    # ------------------------------------------------------------------ main loops
    async def decision_loop(self):
        while True:
            await asyncio.sleep(0.5)
            w = self.world
            if w.paused or not self.bridge["pie"]:
                continue
            self.run_steps()
            now = time.time()
            for m in self.minds.values():
                s = w.survivors[m.id]
                if s.alive and s.spawned and not m.plan:
                    self.next_step(m, s, now)
            if self.llm.group:
                self.group_tick(now)
                continue
            if not self.llm.local_ok:
                continue                      # scripts only: the autopilot above keeps everyone going
            for m in self.minds.values():
                s = w.survivors[m.id]
                if not s.alive or not s.spawned or m.thinking:
                    continue
                busy = bool(m.plan) and m.plan[0]["op"] not in ("idle",)
                if busy and not m.urgent:
                    continue
                if not m.urgent and (now < m.next_decision or self.decisions_in_flight >= 2):
                    continue
                asyncio.create_task(self._decide(m))

    # ---- multi-step plans: queued steps first, scripted survival behaviour when nothing is queued
    def next_step(self, m, s, now):
        if m.steps:
            d = m.steps.pop(0)
            self.apply_decision(m, d | {"thought": "", "remember": ""}, wake=False)
        elif now >= m.auto_at and not (self.llm.can_talk and (m.urgent or m.heard)):
            m.auto_at = now + 8
            d = self.autopilot(s)
            if d:
                self.apply_decision(m, {"say": "", "to": "", "thought": "", "remember": ""} | d, wake=False)

    def autopilot(self, s):
        """Instant, free behaviour while the AI is thinking or unavailable: stay alive, get light, rest, do useful work."""
        w = self.world
        part = w.clock_text()[1]

        def near(test, radius=120):
            best = None
            for i in w.items.values():
                if not i.exists or (i.held_by and i.held_by != s.id) or not test(i):
                    continue
                d = 0.0 if i.held_by == s.id else dist(i.pos, s.pos)
                if d <= radius and (best is None or d < best[0]):
                    best = (d, i)
            return best[1] if best else None

        def fx(need, sign):
            return near(lambda i: i.uses != 0 and w.info(i).get("effects", {}).get(need, 0) * sign > 0)
        use = lambda i: {"action": "use", "target": i.id}
        if s.thirst >= 55:
            i = fx("thirst", -1)
            return use(i) if i else {"action": "drink_lake", "target": ""}
        if s.hunger >= 55:
            i = fx("hunger", -1)
            return use(i) if i else {"action": "gather", "target": "food"}
        if s.health < 50:
            i = fx("health", 1)
            if i:
                return use(i)
        if part in ("dusk", "night") and not w.lit_near(s.pos):
            i = (near(lambda i: "light" in w.info(i) and not i.on and
                      (w.powered(i) if w.info(i)["light"].get("needs_power") else i.charge > 0), 60)
                 or near(lambda i: "power" in w.info(i) and not i.on and i.charge > 0, 60))
            if i:
                return use(i)
        if s.fatigue >= 75 or (part == "night" and s.fatigue >= 45):
            return {"action": "rest", "target": ""}
        i = near(lambda i: bool(i.contains), 60)
        if i:
            return {"action": "open", "target": i.id}
        free = [pk for pk in ("camp", "water_still", "shelter", "food_plot", "distress_beacon") if pk in w.projects and not w.projects[pk]["done"]]
        on = lambda pk: sum(1 for x in self.minds.values() if x.id != s.id and any(st.get("project") == pk for st in x.plan))
        free.sort(key=lambda pk: on(pk) >= 2)           # spread out: at most two per job when there is a choice
        for pk in free:
            if not w.missing_cost(pk) and not w.missing_tools(pk, s):
                return {"action": "work_on", "target": pk}
        for pk in free:
            miss = w.missing_cost(pk)
            if any(r in miss for r in s.pack) or any(w.nearest_node(w.projects[pk]["where"] or s.pos, r) for r in miss):
                return {"action": "work_on", "target": pk}
            if not miss and all(any(i.exists and i.type == t and i.carry and not i.held_by for i in w.items.values()) for t in w.missing_tools(pk, s)):
                return {"action": "work_on", "target": pk}
        return None

    def group_tick(self, now):
        if self.group_busy:
            return
        ready = [m for m in self.minds.values() if self.world.survivors[m.id].alive and self.world.survivors[m.id].spawned]
        urgent = [m for m in ready if m.urgent]
        low = [m for m in ready if len(m.steps) <= 1]
        if urgent and now - self.last_group > 3:
            asyncio.create_task(self._group_decide(urgent + [m for m in low if m not in urgent], PRIO_CHAT))
        elif low and now - self.last_group > self.cfg["ai"]["routine_gap_s"] and self.llm.codex.available(PRIO_ROUTINE):
            asyncio.create_task(self._group_decide(low, PRIO_ROUTINE))

    async def _group_decide(self, minds, prio):
        self.group_busy, self.last_group = True, time.time()
        heard = {m.id: list(m.heard) for m in minds}
        for m in minds:
            m.thinking, m.urgent = True, False
            self.publish("thinking", {"who": m.id, "on": True})
        ok = False
        try:
            d = await self.llm.chat_json(group_messages(minds), GROUP_SCHEMA, priority=prio, codex_only=True)
            for pl in (d or {}).get("plans", []) if isinstance(d, dict) else []:
                who = str(pl.get("who", "")).lower()
                m = next((x for x in minds if who in (x.id, x.spec["name"].lower(), x.spec["name"].split()[0].lower())), None)
                steps = clean_steps(pl.get("steps"))
                if not m or not steps or not self.world.survivors[m.id].alive:
                    continue
                ok = True
                answered = [h for h in m.heard if h in heard[m.id]]
                m.heard = [h for h in m.heard if h not in heard[m.id]]
                m.last_thought = clean_speech(pl.get("thought", ""))[:200]
                if m.last_thought:
                    self.publish("thought", {"who": m.id, "text": m.last_thought})
                note = clean_speech(pl.get("remember", ""))[:120]
                if note and note not in m.notes:
                    m.notes = (m.notes + [note])[-10:]
                m.steps = steps
                # answer people at once; otherwise let the current step finish first
                if answered or (m.plan and m.plan[0]["op"] in ("idle", "rest", "follow")):
                    if m.plan:
                        self.cmd(op="stop", agent=m.id)
                    m.plan = []
                    if m.steps:
                        self.next_step(m, self.world.survivors[m.id], time.time())
        except Exception:
            log.exception("group decision failed")
        finally:
            for m in minds:
                m.thinking = False
                if not ok and heard[m.id]:
                    m.urgent = True          # nobody answered: retry (or let the local model answer)
                self.publish("thinking", {"who": m.id, "on": False})
            self.group_busy = False

    async def _decide(self, m):
        self.decisions_in_flight += 1
        self.publish("thinking", {"who": m.id, "on": True})
        try:
            d = await m.decide(self.llm)
        finally:
            self.decisions_in_flight -= 1
            self.publish("thinking", {"who": m.id, "on": False})
        m.next_decision = time.time() + self.cfg["sim"]["decision_cooldown_s"] + random.uniform(0, 6)
        if d:
            self.apply_decision(m, d)
        else:
            m.last_result = "you hesitated."

    async def world_loop(self):
        last_hour_beat = None
        while True:
            await asyncio.sleep(1.0)
            self.world.running = self.bridge_state()["connected"] and self.bridge["pie"]
            self.world.tick()
            self.regrow()
            for iid, on in self.world.power_changes:
                self.cmd(op="light", item=iid, on=on)
            self.world.power_changes = []
            w0 = self.world
            if "harvest_ready" in w0.flags and w0.projects["food_plot"]["where"]:
                w0.flags.discard("harvest_ready")
                px, py = w0.projects["food_plot"]["where"]
                for k in range(2):
                    iid = w0.new_item_id("tree_pod")
                    ni = w0.ensure_item(iid, "tree_pod")
                    ni.pos = (px + random.uniform(-1.5, 1.5), py + random.uniform(-1.5, 1.5), 0.0)
                    self.cmd(op="spawn_item", item=iid, type="tree_pod", x=ni.pos[0] * 100, y=ni.pos[1] * 100)
                self.event("The food plot has fresh pods ready to pick.", pos=(px, py, 0))
            for sv in self.world.survivors.values():
                if not sv.alive and sv.id in self.minds and self.minds[sv.id].plan:
                    self.minds[sv.id].plan = []
                    self.cmd(op="die", agent=sv.id)
            w = self.world
            if w.rescue_eta is not None and w.minutes >= w.rescue_eta and "rescued" not in w.flags:
                w.flags.add("rescued")
                self.event("A thunderous roar splits the sky: the rescue ship descends on columns of light beside the lake.", kind="global")
                self.cmd(op="notify", text="RESCUE SHIP HAS LANDED", color="#7dd27a", dur=15)
                for sv in w.survivors.values():
                    sv.morale = 100.0
            if self.director:
                await self.director.tick()
            self.publish("state", self.world.to_dict() | {"minds": self.minds_state(), "llm": self.llm.stats | {"busy": self.llm.busy, "queue": self.llm.queue.qsize(), "model": self.llm.cfg["model"]},
                                                          "bridge": self.bridge_state(), "calls": self.calls[-30:]})

    def bridge_state(self):
        return {"connected": time.time() - self.bridge["last_sync"] < 5, "pie": self.bridge["pie"]}

    def minds_state(self):
        return {k: {"thinking": m.thinking, "thought": m.last_thought, "plan": [p["op"] for p in m.plan],
                    "notes": m.notes[-5:], "last_result": m.last_result} for k, m in self.minds.items()}

    # ------------------------------------------------------------------ persistence
    def save(self, name="autosave"):
        w = self.world
        data = {"minutes": w.minutes, "weather": w.weather, "flags": sorted(w.flags), "projects": w.projects, "nodes": w.nodes,
                "survivors": {k: s.to_dict() for k, s in w.survivors.items()},
                "items": {k: i.to_dict() | {"contains": i.contains, "exists": i.exists} for k, i in w.items.items()},
                "events": [e.to_dict() for e in w.events[-120:]],
                "minds": {k: {"notes": m.notes, "last_result": m.last_result} for k, m in self.minds.items()},
                "beats": [list(b) for b in (self.director.done_beats if self.director else [])],
                "next_item": w._next_item, "calls": self.calls[-60:], "call_id": self._call_id,
                "rescue_eta": w.rescue_eta, "rescue_told": w.rescue_told}
        os.makedirs(self.save_dir, exist_ok=True)
        with open(os.path.join(self.save_dir, name + ".json"), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)

    def load(self, name="autosave"):
        path = os.path.join(self.save_dir, name + ".json")
        if not os.path.exists(path):
            return False
        d = json.load(open(path, encoding="utf-8"))
        w = self.world
        w.minutes, w.weather, w.flags, w._next_item = d["minutes"], d["weather"], set(d["flags"]), d.get("next_item", 1000)
        for k, p in d["projects"].items():
            if k in w.projects:
                fixed = self.world.site.get("build_sites", {}).get(k)
                w.projects[k].update({f: p[f] for f in p if f != "work" and not (f == "where" and fixed)})
                w.projects[k].setdefault("stock", {})
                if w.projects[k]["progress"] and not w.projects[k]["done"] and not w.projects[k]["stock"]:
                    w.projects[k]["progress"] = 0          # saves from before material costs existed
        for k, n in d.get("nodes", {}).items():
            w.nodes[k] = n
        for k, sd in d["survivors"].items():
            s = w.survivors.get(k)
            if s:
                for f in ("hunger", "thirst", "fatigue", "health", "morale", "injury", "sick", "carrying", "alive"):
                    setattr(s, f, sd[f])
                s.pack = sd.get("pack", {})
                s.pos = tuple(sd["pos"])
                s.spawned = False
        for k, idd in d["items"].items():
            it = w.ensure_item(k, idd["type"])
            if it:
                it.pos, it.held_by, it.uses, it.contains, it.exists = tuple(idd["pos"]), idd["held_by"], idd["uses"], idd["contains"], idd["exists"]
                it.label = idd["label"]
                it.on, it.charge = idd.get("on", False), idd.get("charge", it.charge)
        for e in d["events"]:
            w.log(e["text"], kind=e["kind"], who=e["who"]).t = e["t"]
        self.calls, self._call_id = d.get("calls", []), d.get("call_id", 0)
        w.rescue_eta, w.rescue_told = d.get("rescue_eta"), d.get("rescue_told", False)
        if self.director:
            self.director.done_beats = {tuple(b) for b in d.get("beats", [])}
        for k, md in d["minds"].items():
            if k in self.minds:
                self.minds[k].notes, self.minds[k].last_result = md["notes"], md["last_result"]
        return True

    async def autosave_loop(self):
        while True:
            await asyncio.sleep(self.cfg["sim"]["autosave_s"])
            try:
                self.save()
            except Exception as e:
                log.warning("autosave failed: %s", e)
