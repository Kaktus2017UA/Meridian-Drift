"""Agent minds: prompt building, decision parsing and turning decisions into world changes + bridge commands."""
import math
import random
import re
import time

from llm import PRIO_CHAT, PRIO_ROUTINE
from world import dist

ACTIONS = ["idle", "call_earth", "move_to", "pick_up", "drop", "give", "use", "switch_off", "open", "work_on", "gather", "drink_lake", "rest", "follow", "explore"]
DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "say": {"type": "string"},
        "to": {"type": "string"},
        "action": {"type": "string", "enum": ACTIONS},
        "target": {"type": "string"},
        "remember": {"type": "string"},
    },
    "required": ["thought", "say", "action", "target"],
}
# words that would break the characters' belief that this is real life
META = re.compile(r"\b(AI|A\.I\.|language model|simulation|simulated|video ?game|NPC|player character|prompt|JSON|roleplay|role-play)\b", re.I)
REACH = 3.5


def clean_speech(text):
    text = (text or "").strip().strip('"').strip()
    text = META.sub("", text)
    for q, plain in (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'), ("—", " - "), ("–", "-"), ("…", "...")):
        text = text.replace(q, plain)          # the in-game bubble font has no curly quotes
    return re.sub(r"\s{2,}", " ", text)[:260]


class Mind:
    def __init__(self, spec, world, cfg, all_specs):
        self.spec = spec
        self.id = spec["id"]
        self.world = world
        self.cfg = cfg
        self.notes = []
        self.results = []
        self.last_result = "You just came to your senses after the crash."
        self.steps = []         # queued decisions of a multi-step plan (group AI)
        self.auto_at = 0.0      # scripted behaviour cooldown
        self.plan = []          # queued steps: dicts with "op"
        self.step_started = 0.0
        self.urgent = False
        self.heard = []         # lines addressed to this survivor that still need an answer
        self.next_decision = time.time() + random.uniform(2, 10)
        self.thinking = False
        self.last_thought = ""
        self.last_decision = None
        others = [s for s in all_specs if s["id"] != self.id]
        crew = "; ".join(f"{o['name']} ({o['role']})" for o in others)
        earth = cfg["player"]["name"]
        self.system = (
            f"You are {spec['name']}, {spec['age']}, {spec['role']} aboard the cargo transport Meridian Drift. "
            f"Personality: {spec['personality']} Skills: {spec['skills']}. Your personal goal: {spec['goal']}\n"
            "What happened: a few hours ago the Meridian Drift lost its starboard reactor and crash-landed on an "
            "uncharted planet. The air is thin but breathable, the sky is teal, two moons are visible, there is a lake "
            "nearby and strange purple, crimson and teal plants. The ship broke in two; supplies are scattered around the wreck. "
            f"Other survivors: {crew}.\n"
            f"Contact with Earth: the cockpit comms console (place wreck_front) still holds a QLink deep-space relay to {earth} "
            "on Earth. Use action call_earth to report problems, ask for advice or ask about rescue; put your message in \"say\". "
            "Earth's replies come through your suit radios. Earth also has eyes on you through the ship's little survey drones. "
            "Any rescue ship is days away, so you must keep yourselves alive until it arrives.\n"
            "You are a real person living through this, right now. You feel pain, fear, hope and exhaustion; you must "
            "drink, eat, sleep and treat injuries or you will die. You only know what you see, hear and remember. "
            "Talk like a real crew member under stress: short, natural lines (max 2 sentences), your own voice, never "
            "narrate in third person.\n"
            "Each turn pick exactly ONE action:\n"
            "call_earth (message in \"say\"; you walk to the cockpit console) | "
            "move_to <place, item id or person name> | pick_up <item id> | drop <item id> | "
            "give <item id> (person in \"to\") | use <item id> (eat/drink/treat; to treat someone else put their name in \"to\") | "
            "open <item id> (sealed crates) | work_on <project> (fetches what is missing, carries it to the site and builds) | gather <wood, stone, scrap, fiber or food> (chops trees, breaks rocks, strips hull plates, picks bushes; takes the nearest) | "
            "drink_lake (only at lake_shore; water may be unsafe) | "
            "rest | follow <person name> | explore <place> | idle.\n"
            "Power and light: 'use' a generator, power cell, floodlight or lantern to switch it on; switch_off <item id> turns it off. The generator needs a "
            "fuel canister next to it; a floodlight needs a running generator or a switched-on power cell within 15 m. "
            "Food eaten by a camp fire with the cooking pot close by is cooked (safer, more filling).\n"
            "Use the exact ids from the lists. You walk there automatically if something is out of reach. "
            "\"say\" may be empty; \"to\" is a crew member's name, \"everyone\" or \"Earth\". \"thought\": one short private sentence. "
            "\"remember\": something worth remembering, or empty."
        )

    @property
    def last_result(self):
        return self.results[-1] if self.results else ""

    @last_result.setter
    def last_result(self, text):
        if text and (not self.results or self.results[-1] != text):
            self.results = (self.results + [text])[-6:]

    # ------------------------------------------------------------------ perception -> prompt
    def prompt(self):
        w = self.world
        s = w.survivors[self.id]
        clock, part = w.clock_text()
        lines = [f"TIME: {clock}. WEATHER: {w.weather}."]
        carry = ", ".join(f"{w.items[i].label} ({i})" for i in s.carrying if i in w.items) or "nothing"
        held = "; ".join(f"{w.items[i].label} {w.light_status(w.items[i])}" for i in s.carrying
                         if i in w.items and w.light_status(w.items[i]))
        lines.append(f"YOU: {s.needs_text()}. You are {s.activity}. You carry: {carry}." + (f" ({held})" if held else ""))
        ppl = []
        for d, o in w.nearby_people(s, 400):
            what = ", ".join(w.items[i].label for i in o.carrying if i in w.items)
            state = "dead" if not o.alive else o.activity
            ppl.append(f"{o.name} ({o.role}) {d:.0f} m, {state}" + (f", carrying {what}" if what else ""))
        lines.append("PEOPLE: " + ("; ".join(ppl) if ppl else "nobody in sight"))
        its = []
        for d, it in w.nearby_items(s, 70)[:9]:
            extra = " (sealed)" if it.contains else ""
            if it.uses > 0 and it.type in ("water_jug", "water_can", "ration_can", "medkit", "fuel_can", "propane", "food_pack"):
                extra += f" ({it.uses} uses left)"
            st = w.light_status(it)
            if st:
                extra += f" ({st})"
            its.append(f"{it.id} = {it.label}{extra}, {d:.0f} m")
        lines.append("ITEMS NEARBY: " + ("; ".join(its) if its else "none"))
        pl = sorted(((dist(p["pos"], s.pos), k, p["label"]) for k, p in w.places.items()))
        lines.append("PLACES: " + "; ".join(f"{k} {d:.0f} m" for d, k, lab in pl))
        pj = []
        for k, p in w.projects.items():
            if p["done"]:
                pj.append(f"{k}: DONE")
                continue
            miss, tools = w.missing_cost(k), w.missing_tools(k, s)
            pj.append(f"{k}: built {p['progress']}/{p['work']}" + (f", {dist(p['where'], s.pos):.0f} m" if p["where"] else "") +
                      (", still needs " + ", ".join(f"{n} {r}" for r, n in miss.items()) if miss else ", materials ready") +
                      (f", and {', '.join(tools)} at the site" if tools else ""))
        res = []
        for r in w.catalog.get("resources", {}):
            n = w.nearest_node(s.pos, r)
            if n:
                res.append(f"{r} ({w.catalog['nodes'][n['type']]['label']} {dist(n['pos'], s.pos):.0f} m)")
        if res:
            lines.append("RESOURCES: " + ", ".join(res))
        if s.pack:
            lines.append("ON YOUR BACK: " + ", ".join(f"{n} {r}" for r, n in s.pack.items()))
        lines.append("PROJECTS: " + "; ".join(pj))
        ev = w.perceived_events(s, w.cfg["sim"]["max_recent_events"])
        if ev:
            lines.append("RECENT:\n" + "\n".join(f"- [{e.t.split(', ')[-1]}] {e.text}" for e in ev))
        if self.notes:
            lines.append("YOUR NOTES: " + " | ".join(self.notes[-8:]))
        if "earth_contacted" not in w.flags:
            lines.append("COMMS: nobody has talked to Earth yet; the cockpit console still shows a live QLink carrier.")
        urgent = [(k, v) for k, v in (("thirst", s.thirst), ("hunger", s.hunger)) if v >= 55]
        if s.health < 55:
            urgent.append(("health", 100 - s.health))
        for need, lvl in sorted(urgent, key=lambda x: -x[1]):
            opts = sorted(((dist(i.pos, s.pos) if i.held_by != s.id else 0.0, i) for i in w.items.values()
                          if i.exists and i.uses != 0 and (not i.held_by or i.held_by == s.id)
                          and w.info(i).get("effects", {}).get(need, 0) * (1 if need == "health" else -1) > 0),
                          key=lambda x: x[0])
            hint = "; ".join(f"use {i.id} ({i.label}, {d:.0f} m)" for d, i in opts[:3])
            extra = {"thirst": " or drink_lake at lake_shore (risky unless the water purifier is built)",
                     "hunger": " or gather food", "health": ""}[need]
            word = {"thirst": "dangerously thirsty", "hunger": "weak with hunger", "health": "badly hurt"}[need]
            lines.append(f"URGENT: you are {word}; this will kill you if you ignore it. Deal with it before anything else: "
                         + (hint or "nothing suitable is close") + extra + ".")
        if part in ("dusk", "night"):
            lit = w.lit_near(s.pos) or any(i.type == "fire_pit" and i.exists and dist(i.pos, s.pos) < 8 for i in w.items.values())
            if not lit:
                opts = sorted(((dist(i.pos, s.pos), i) for i in w.items.values()
                               if i.exists and ("light" in w.info(i) or "power" in w.info(i)) and not i.on and dist(i.pos, s.pos) < 80),
                              key=lambda x: x[0])
                hint = "; ".join(f"{i.id} ({i.label}, {w.light_status(i)}, {d:.0f} m)" for d, i in opts[:4])
                lines.append("DARK: " + ("night is falling" if part == "dusk" else "it is night") +
                             " and there is no light where you are; you can barely see your hands." +
                             (f" Switch-on options (action use): {hint}." if hint else " Find a lantern or get the generator running."))
        if w.rescue_known():
            lines.append("RESCUE: " + w.rescue_text())
        lines.append("LAST: " + " / ".join(self.results[-4:]))
        if self.heard:
            lines.append("SOMEONE IS TALKING TO YOU: " + " / ".join(self.heard) +
                         " -- Answer them properly in \"say\" (put their name in \"to\"), then act.")
        lines.append("What do you do now?")
        return "\n".join(lines)

    async def decide(self, llm):
        prio = PRIO_CHAT if self.urgent else PRIO_ROUTINE
        self.urgent = False
        self.thinking = True
        try:
            d = await llm.chat_json([{"role": "system", "content": self.system}, {"role": "user", "content": self.prompt()}],
                                    DECISION_SCHEMA, priority=prio)
        finally:
            self.thinking = False
        self.heard = []
        if not isinstance(d, dict):
            return None
        d["action"] = d.get("action") if d.get("action") in ACTIONS else "idle"
        d["say"] = clean_speech(d.get("say", ""))
        if re.fullmatch(r"[a-z_]+_\d+", d["say"]) or d["say"].lower() == (d.get("target") or "").lower():
            d["say"] = ""  # the model sometimes echoes an item id instead of speaking
        d["thought"] = clean_speech(d.get("thought", ""))[:200]
        self.last_thought = d["thought"]
        self.last_decision = d
        return d

    # ------------------------------------------------------------------ resolution
    def resolve_target(self, target):
        """Return ('item', Item) | ('person', Survivor) | ('place', key) | ('project', key) | (None, None)."""
        w = self.world
        t = (target or "").strip().strip(".").lower()
        if not t:
            return None, None
        if t in w.items and w.items[t].exists:
            return "item", w.items[t]
        for sv in w.survivors.values():
            if t == sv.id or t == sv.name.lower() or t == sv.name.split()[0].lower():
                return "person", sv
        if t in w.places:
            return "place", t
        if t in w.projects:
            return "project", t
        # fuzzy: label match on nearby items, or place/project contained in text
        s = w.survivors[self.id]
        for d, it in w.nearby_items(s, 80):
            if t in it.label.lower() or it.type in t:
                return "item", it
        for k in list(w.places) + list(w.projects):
            if k in t.replace(" ", "_"):
                return ("place" if k in w.places else "project"), k
        return None, None


def place_pos(world, key):
    return world.places[key]["pos"]


# ---------------------------------------------------------------- one request, several survivors, several steps each (Codex)
_STEP = {"type": "object", "properties": {"say": {"type": "string"}, "to": {"type": "string"},
                                          "action": {"type": "string", "enum": ACTIONS}, "target": {"type": "string"}}}
GROUP_SCHEMA = {"type": "object", "properties": {"plans": {"type": "array", "items": {"type": "object", "properties": {
    "who": {"type": "string"}, "thought": {"type": "string"}, "remember": {"type": "string"},
    "steps": {"type": "array", "items": _STEP}}}}}}
GROUP_RULES = (
    "Several people are listed below. Each one knows ONLY what is written in their own section; keep their voices distinct. "
    "For EVERY person listed return one plan: \"who\" (their id), a short private \"thought\", \"remember\" (or empty), and 3 to 6 "
    "\"steps\" they carry out in order over the next minute or two. A step is one action with an optional short spoken line "
    "(\"say\", max 2 sentences, usually empty for routine steps). Walking there is automatic, so don't add move_to before using an "
    "item. Don't use a light, power cell or generator that is already lit, on or running. Don't send two "
    "people for the same item. Cooperate, divide work, and make steady progress: water, food, light, warmth, then BUILD: give people with nothing urgent several work_on or gather steps. "
    "If someone is being talked to, their FIRST step must answer it. An answer to Earth has \"to\" = \"Earth\"; it is sent from "
    "the console, so use it only to answer Earth or for real news."
)


def group_messages(minds):
    common = minds[0].system
    who = common.split("What happened:")[0]
    shared = common[len(who):].replace("Each turn pick exactly ONE action:", "Actions:")
    shared = re.sub(r"Other survivors: .*?\n", "", shared, count=1, flags=re.S)
    parts = []
    for m in minds:
        intro = m.system.split("What happened:")[0].strip()
        parts.append(f"=== PERSON id: {m.id}\n{intro}\n{m.prompt().replace('What do you do now?', '').strip()}")
    return [{"role": "system", "content": shared + "\n\n" + GROUP_RULES}, {"role": "user", "content": "\n\n".join(parts)}]


def clean_steps(raw):
    out = []
    for st in (raw or [])[:6]:
        if isinstance(st, dict) and st.get("action") in ACTIONS:
            say = clean_speech(st.get("say", ""))
            if re.fullmatch(r"[a-z_]+_\d+", say):
                say = ""
            out.append({"action": st["action"], "target": str(st.get("target", "")), "to": str(st.get("to", "")), "say": say})
    return out
