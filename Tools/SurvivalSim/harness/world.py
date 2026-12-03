"""Authoritative simulation state: clock, weather, survivors' needs, items, projects, places and the event log.
Unreal is authoritative for positions (sent each bridge sync); everything else lives here."""
import math
import random
import time

NEED_KEYS = ("hunger", "thirst", "fatigue")


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


class Event:
    __slots__ = ("t", "text", "pos", "kind", "who", "audible")

    def __init__(self, t, text, pos=None, kind="info", who=None, audible=True):
        self.t, self.text, self.pos, self.kind, self.who, self.audible = t, text, pos, kind, who, audible

    def to_dict(self):
        return {"t": self.t, "text": self.text, "kind": self.kind, "who": self.who}


class Survivor:
    def __init__(self, spec, is_player=False):
        self.id = spec["id"]
        self.name = spec["name"]
        self.is_player = is_player
        self.role = spec.get("role", "")
        self.pos = (0.0, 0.0, 0.0)
        self.yaw = 0.0
        self.hunger = spec.get("hunger", 25.0)
        self.thirst = spec.get("thirst", 30.0)
        self.fatigue = spec.get("fatigue", 35.0)
        self.health = float(spec.get("health", 90))
        self.morale = float(spec.get("morale", 45))
        self.injury = spec.get("injury", "")
        self.sick = 0.0
        self.carrying = []
        self.pack = {}               # building material on their back: {"wood": 2}
        self.activity = "standing"
        self.busy_until = 0.0
        self.alive = True
        self.spawned = False

    def needs_text(self):
        def lvl(v, words):
            return words[min(len(words) - 1, int(v / 100 * len(words)))]
        parts = [
            "hunger: " + lvl(self.hunger, ["fed", "a bit hungry", "hungry", "very hungry", "starving"]),
            "thirst: " + lvl(self.thirst, ["fine", "a bit thirsty", "thirsty", "parched", "dehydrated"]),
            "tiredness: " + lvl(self.fatigue, ["rested", "a bit tired", "tired", "exhausted", "collapsing"]),
            "health: " + lvl(100 - self.health, ["good", "hurting", "injured", "badly injured", "dying"]),
            "mood: " + lvl(100 - self.morale, ["hopeful", "steady", "worried", "scared", "despairing"]),
        ]
        if self.injury:
            parts.append("injury: " + self.injury)
        if self.sick > 0:
            parts.append("you feel sick (bad water?)")
        return ", ".join(parts)

    def to_dict(self):
        return {k: (round(v, 1) if isinstance(v, float) else v) for k, v in {
            "id": self.id, "name": self.name, "role": self.role, "pos": [round(c, 1) for c in self.pos],
            "hunger": self.hunger, "thirst": self.thirst, "fatigue": self.fatigue, "health": self.health,
            "morale": self.morale, "injury": self.injury, "sick": self.sick, "carrying": self.carrying, "pack": self.pack,
            "activity": self.activity, "alive": self.alive, "is_player": self.is_player}.items()}


class Item:
    def __init__(self, iid, typ, catalog):
        self.id, self.type = iid, typ
        info = catalog["items"][typ]
        self.label = info["label"]
        self.uses = info.get("uses", -1)
        self.carry = info.get("carry", True)
        self.contains = list(info.get("contains", []))
        self.pos = (0.0, 0.0, 0.0)
        self.held_by = None
        self.exists = True
        self.on = False                       # lights, generator, power cell
        pw, li = info.get("power", {}), info.get("light", {})
        self.charge = float(pw.get("hours", li.get("hours", 0.0)))   # fuel / battery hours left

    def to_dict(self):
        return {"id": self.id, "type": self.type, "label": self.label, "uses": self.uses,
                "pos": [round(c, 1) for c in self.pos], "held_by": self.held_by, "on": self.on, "charge": round(self.charge, 1)}


class World:
    def __init__(self, cfg, catalog, site):
        self.cfg = cfg
        self.catalog = catalog
        self.site = site
        self.minutes = cfg["sim"]["start_hour"] * 60.0  # sim minutes since day 1 00:00
        self.weather = "clear, warm wind"
        self.survivors = {}
        self.items = {}
        self.projects = {k: {"progress": 0, "work": v["work"], "done": False, "where": None} for k, v in catalog["projects"].items()}
        self.events = []
        self.flags = set()
        self.player_id = None
        self._next_item = 1000
        self.last_real = time.time()
        self.paused = False
        self.running = False         # set by the sim while a Play session is connected
        self.rescue_eta = None       # sim minute when the rescue ship lands (set by Mission Control)
        self.rescue_told = False     # survivors have been told the ETA
        self.places = self._places()
        self.nodes = {}              # harvestable trees, rocks, scrap and bushes reported by Unreal
        for k, pos in site.get("build_sites", {}).items():
            if k in self.projects:
                self.projects[k]["where"] = tuple(pos)      # fixed sites: the level holds the (hidden) finished structures
        for p in self.projects.values():
            p.setdefault("stock", {})
        self.power_changes = []      # (item id, on) for the sim to forward to Unreal
        self.plot_harvest = 0.0      # sim minute of the next food-plot yield

    # ------------------------------------------------------------------ places
    def _places(self):
        sx, sy = self.site["site_m"]
        yaw = math.radians(self.site["site_yaw"])
        scale = self.site.get("ship_scale", 1.6)
        out = {}
        for k, v in self.catalog["places"].items():
            if "local" in v:
                lx, ly = v["local"][0] * scale, v["local"][1] * scale
                out[k] = {"label": v["label"], "pos": (sx + lx * math.cos(yaw) - ly * math.sin(yaw), sy + lx * math.sin(yaw) + ly * math.cos(yaw))}
            else:
                out[k] = {"label": v["label"], "pos": tuple(v["world_m"])}
        return out

    def site_local_to_world(self, lx, ly):
        sx, sy = self.site["site_m"]
        yaw = math.radians(self.site["site_yaw"])
        scale = self.site.get("ship_scale", 1.6)
        lx, ly = lx * scale, ly * scale
        return sx + lx * math.cos(yaw) - ly * math.sin(yaw), sy + lx * math.sin(yaw) + ly * math.cos(yaw)

    # ------------------------------------------------------------------ clock
    def clock_text(self):
        day = int(self.minutes // 1440) + 1
        h = (self.minutes % 1440) / 60
        hh, mm = int(h), int((h % 1) * 60)
        if 5 <= h < 7:
            part = "dawn"
        elif 7 <= h < 17:
            part = "day"
        elif 17 <= h < 19.5:
            part = "dusk"
        else:
            part = "night"
        return f"day {day}, {hh:02d}:{mm:02d} ({part})", part

    def hour(self):
        return (self.minutes % 1440) / 60

    def tick(self):
        now = time.time()
        dt_real = now - self.last_real
        self.last_real = now
        if self.paused or not self.running:
            return 0.0   # the clock and needs only advance while Unreal is in Play mode
        dmin = dt_real * self.cfg["sim"]["sim_minutes_per_real_second"]
        self.minutes += dmin
        hrs = dmin / 60.0
        night = self.clock_text()[1] == "night"
        self.tick_power(hrs)
        for s in self.survivors.values():
            if s.is_player or not s.alive:
                continue
            s.hunger = min(100, s.hunger + 4.0 * hrs)
            s.thirst = min(100, s.thirst + (7.5 if not night else 4.0) * hrs)
            resting = s.activity.startswith("resting")
            sheltered = self.in_shelter(s)
            s.fatigue = max(0, min(100, s.fatigue + ((-28.0 if sheltered else -18.0) if resting else 3.5) * hrs))
            if s.sick > 0:
                s.sick = max(0, s.sick - hrs)
                s.health -= 2.0 * hrs
            if s.thirst > 85:
                s.health -= 4.0 * hrs
            if s.hunger > 90:
                s.health -= 2.0 * hrs
            if s.thirst < 60 and s.hunger < 70 and s.sick == 0:
                s.health = min(100, s.health + (1.5 if resting else 0.4) * hrs)
            near_fire = any(i.type == "fire_pit" and i.exists and dist(i.pos, s.pos) < 8 for i in self.items.values())
            lit = near_fire or self.lit_near(s.pos)
            if night and not lit:
                s.morale -= (0.7 if sheltered else 1.5) * hrs
            if near_fire:
                s.morale = min(100, s.morale + 1.0 * hrs)
            elif night and lit:
                s.morale = min(100, s.morale + 0.5 * hrs)
            s.morale = max(0, min(100, s.morale))
            if s.health <= 0 and s.alive:
                s.alive = False
                s.activity = "dead"
                self.log(f"{s.name} has died.", kind="death", who=s.id, pos=s.pos)
        return dmin

    # ------------------------------------------------------------------ power and light
    POWER_RANGE_M = 15.0

    def info(self, it):
        return self.catalog["items"][it.type]

    def powered(self, it):
        """A floodlight is powered by a running generator or a switched-on, charged power cell within 15 m."""
        for o in self.items.values():
            if o.exists and o.on and o.charge > 0 and "power" in self.info(o) and dist(o.pos, it.pos) <= self.POWER_RANGE_M:
                return o
        return None

    def set_on(self, it, on):
        if it.on != on:
            it.on = on
            if "light" in self.info(it):
                self.power_changes.append((it.id, on))

    def lit_near(self, pos):
        for it in self.items.values():
            li = self.info(it).get("light") if it.exists else None
            if li and it.on and dist(it.pos, pos) <= li["radius_m"] * 0.6:
                return True
        return False

    def light_status(self, it):
        info = self.info(it)
        if "power" in info:
            if info["power"]["kind"] == "fuel":
                return f"{'running' if it.on else 'off'}, fuel for {it.charge:.0f} h"
            return f"{'on' if it.on else 'off'}, {it.charge:.0f} h of charge"
        li = info.get("light")
        if not li:
            return ""
        if it.on:
            return "lit"
        if li.get("needs_power"):
            return "off" + ("" if self.powered(it) else ", no power within 15 m")
        return f"off, battery {it.charge:.0f} h"

    def tick_power(self, hrs):
        if hrs <= 0:
            return
        gens = [o for o in self.items.values() if o.exists and o.on and self.info(o).get("power", {}).get("kind") == "fuel"]
        for it in list(self.items.values()):
            if not it.exists:
                continue
            info = self.info(it)
            if "power" in info and it.on:
                if info["power"]["kind"] == "battery":
                    load = sum(1 for o in self.items.values() if o.exists and o.on and self.info(o).get("light", {}).get("needs_power")
                               and self.powered(o) is it)
                    it.charge -= hrs * load
                else:
                    it.charge -= hrs
                if it.charge <= 0:
                    it.charge = 0.0
                    self.set_on(it, False)
                    self.log(f"The {it.label} {'sputters and dies: out of fuel' if info['power']['kind'] == 'fuel' else 'is drained flat'}.",
                             pos=it.pos)
            if info.get("power", {}).get("kind") == "battery" and any(dist(g.pos, it.pos) <= self.POWER_RANGE_M for g in gens):
                it.charge = min(float(info["power"]["hours"]), it.charge + 2.0 * hrs)
            li = info.get("light")
            if li and it.on:
                if li.get("needs_power"):
                    if not self.powered(it):
                        self.set_on(it, False)
                        self.log(f"The {it.label} goes dark: it has lost power.", pos=it.pos)
                else:
                    it.charge -= hrs
                    if it.charge <= 0:
                        it.charge = 0.0
                        self.set_on(it, False)
                        self.log(f"The {it.label} flickers out: battery empty.", pos=it.pos)
        # food plot yields fresh pods
        if self.projects.get("food_plot", {}).get("done") and self.minutes >= self.plot_harvest:
            self.plot_harvest = self.minutes + 12 * 60
            self.flags.add("harvest_ready")

    # ------------------------------------------------------------------ resources and building
    def missing_cost(self, pk):
        cost, stock = self.catalog["projects"][pk].get("cost", {}), self.projects[pk].get("stock", {})
        return {r: n - stock.get(r, 0) for r, n in cost.items() if n > stock.get(r, 0)}

    def missing_tools(self, pk, s):
        """Item types the project still needs within 10 m of its site (or in this survivor's hands)."""
        info, where = self.catalog["projects"][pk], self.projects[pk]["where"] or s.pos[:2]
        return [t for t in info.get("needs", []) + info.get("tools", [])
                if not any(i.exists and i.type == t and (i.held_by == s.id or (not i.held_by and dist(i.pos, where) <= 10))
                           for i in self.items.values())]

    def nearest_node(self, pos, res, radius=400):
        best = None
        for n in self.nodes.values():
            if n["amount"] > 0 and self.catalog["nodes"][n["type"]]["gives"] == res:
                d = dist(n["pos"], pos)
                if d <= radius and (best is None or d < best[0]):
                    best = (d, n)
        return best[1] if best else None

    def build_frac(self, pk):
        p = self.projects[pk]
        return 1.0 if p["done"] else p["progress"] / max(1, p["work"])

    def in_shelter(self, s):
        pr = self.projects.get("shelter")
        return bool(pr and pr["done"] and pr["where"] and dist(pr["where"], s.pos) <= 10)

    # ------------------------------------------------------------------ events
    def log(self, text, kind="info", who=None, pos=None, audible=True):
        e = Event(self.clock_text()[0], text, pos, kind, who, audible)
        self.events.append(e)
        self.events = self.events[-400:]
        return e

    def perceived_events(self, s, n):
        """Events the survivor could know about: global ones, their own, or ones within hearing radius."""
        r = self.cfg["sim"]["hearing_radius_m"]
        out = []
        for e in reversed(self.events):
            if e.kind in ("global", "director", "radio") or e.who == s.id or e.pos is None or dist(e.pos, s.pos) <= r:
                out.append(e)
            if len(out) >= n:
                break
        return list(reversed(out))

    # ------------------------------------------------------------------ items
    def new_item_id(self, typ):
        self._next_item += 1
        return f"{typ}_{self._next_item}"

    def ensure_item(self, iid, typ):
        if iid not in self.items and typ in self.catalog["items"]:
            self.items[iid] = Item(iid, typ, self.catalog)
        return self.items.get(iid)

    def item_at(self, s, iid, reach=3.5):
        it = self.items.get(iid)
        if not it or not it.exists:
            return None, "there is no such item"
        if it.held_by == s.id:
            return it, ""
        if it.held_by:
            return None, f"{self.survivors[it.held_by].name} is holding it"
        if dist(it.pos, s.pos) > reach:
            return None, "it is too far away"
        return it, ""

    def nearby_items(self, s, radius=60):
        res = []
        for it in self.items.values():
            if not it.exists or it.held_by:
                continue
            d = dist(it.pos, s.pos)
            if d <= radius:
                res.append((d, it))
        res.sort(key=lambda x: x[0])
        return res

    def nearby_people(self, s, radius=200):
        res = []
        for o in self.survivors.values():
            if o.id == s.id or not o.spawned:
                continue
            res.append((dist(o.pos, s.pos), o))
        res.sort(key=lambda x: x[0])
        return [x for x in res if x[0] <= radius]

    def place_near(self, pos, radius=25):
        best = None
        for k, p in self.places.items():
            d = dist(p["pos"], pos)
            if d <= radius and (best is None or d < best[0]):
                best = (d, k)
        return best[1] if best else None

    # ------------------------------------------------------------------ rescue
    def rescue_known(self):
        return self.rescue_told and self.rescue_eta is not None

    def rescue_hours_left(self):
        return None if self.rescue_eta is None else max(0.0, (self.rescue_eta - self.minutes) / 60.0)

    def rescue_text(self):
        h = self.rescue_hours_left()
        if h is None:
            return "unknown"
        if h <= 0:
            return "the rescue ship should be landing now"
        return f"Earth says the rescue ship lands in about {h:.0f} hours ({h / 24:.1f} days)"

    # ------------------------------------------------------------------ snapshot for UIs
    def to_dict(self):
        clock, part = self.clock_text()
        return {"clock": clock, "part": part, "weather": self.weather, "paused": self.paused,
                "rescue_eta_h": self.rescue_hours_left(), "rescue_told": self.rescue_told,
                "survivors": [s.to_dict() for s in self.survivors.values()],
                "items": [i.to_dict() for i in self.items.values() if i.exists],
                "projects": self.projects, "flags": sorted(self.flags),
                "events": [e.to_dict() for e in self.events[-60:]]}
