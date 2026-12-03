"""Story director: turns the operator's scenario text into in-world happenings, and runs timed story beats.
The survivors only ever perceive the resulting narration as things that happen to them."""
import logging
import random
import time

from llm import PRIO_DIRECTOR

log = logging.getLogger("director")


class Director:
    def __init__(self, sim):
        self.sim = sim
        self.queue = []
        self.done_beats = set()
        self.last_random = time.time()
        items = list(sim.catalog["items"].keys())
        people = [a["name"] for a in sim.cfg["agents"]] + [sim.cfg["player"]["name"], "everyone"]
        self.schema = {
            "type": "object",
            "properties": {
                "narration": {"type": "string"},
                "weather": {"type": "string"},
                "spawn": {"type": "array", "items": {"type": "object", "properties": {
                    "type": {"type": "string", "enum": items},
                    "near": {"type": "string"}}, "required": ["type", "near"]}},
                "effects": {"type": "array", "items": {"type": "object", "properties": {
                    "who": {"type": "string"},
                    "stat": {"type": "string", "enum": ["hunger", "thirst", "fatigue", "health", "morale"]},
                    "delta": {"type": "number"}}, "required": ["who", "stat", "delta"]}},
            },
            "required": ["narration", "weather", "spawn", "effects"],
        }
        self.system = (
            "You are the hidden narrator of a survival story on an alien planet. Five crash survivors live through it "
            f"({', '.join(people[:-1])}). The operator gives you a scenario idea. Turn it into what physically happens "
            "in the world right now, written in present tense, second person plural ('you hear...', 'a gust of wind...'), "
            "1-3 vivid sentences, no mention of operators, games, scenarios or narrators. Optionally change the weather "
            "(empty string = unchanged), spawn items from the allowed list near a place "
            "(wreck_front, wreck_rear, debris_field, lake_shore, grove, cliffs) or near a person, and apply small effects "
            "(-30..30) to people's stats. Keep it physically plausible for this planet."
        )

    def submit(self, text):
        self.queue.append(text)

    async def tick(self):
        sim = self.sim
        w = sim.world
        if not sim.bridge.get("pie") or w.paused:
            return
        if self.queue:
            await self.run(self.queue.pop(0))
            return
        clock, part = w.clock_text()
        day = int(w.minutes // 1440) + 1
        beats = {
            ("opening", 0): "You come to your senses beside the broken wreck of the Meridian Drift. Smoke curls from the "
                            "rear hull, and beyond a lake of teal water rise vast striped cliffs under two pale moons. In the cockpit, the comms "
                            "console flickers: QLINK RELAY - CARRIER TO EARTH DETECTED.",
            ("dusk", day): "The light turns copper and the temperature drops fast. Something in the purple brush starts a rhythmic clicking.",
            ("night", day): "Night falls hard. Both moons are up, and the cold seeps through torn uniforms. Far off, something howls once.",
            ("dawn", day): "A thin violet dawn spreads over the lake. Frost glitters on the wreck and on the strange succulents.",
        }
        key = ("opening", 0) if ("opening", 0) not in self.done_beats else (part, day)
        if key in beats and key not in self.done_beats and (key[0] != "dusk" or part == "dusk"):
            self.done_beats.add(key)
            sim.event(beats[key], kind="director")
            sim.cmd(op="notify", text=beats[key], color="#e8d9a8", dur=12)
            return
        # occasional ambient happenings keep the story moving
        if time.time() - self.last_random > 420 and random.random() < 0.02:
            self.last_random = time.time()
            await self.run(random.choice([
                "a dust devil sweeps across the plain and rattles the wreck",
                "something bright streaks across the sky and lands far to the north",
                "a small six-legged animal investigates the camp and steals something shiny",
                "a loose panel on the rear hull collapses, revealing a hidden compartment with a sealed supply crate",
                "the wind shifts and carries a sweet chemical smell from the lake",
            ]))

    async def run(self, text):
        sim = self.sim
        sim.publish("director", {"status": "thinking", "text": text})
        d = await sim.llm.chat_json([{"role": "system", "content": self.system},
                                     {"role": "user", "content": f"Scenario: {text}\nCurrent: {sim.world.clock_text()[0]}, weather {sim.world.weather}."}],
                                    self.schema, priority=PRIO_DIRECTOR, num_predict=260)
        if not isinstance(d, dict):
            sim.publish("director", {"status": "failed", "text": text})
            return
        self.apply(d)

    def apply(self, d):
        sim = self.sim
        w = sim.world
        narration = (d.get("narration") or "").strip()
        if narration:
            sim.event(narration, kind="director")
            sim.cmd(op="notify", text=narration, color="#e8d9a8", dur=12)
        if d.get("weather"):
            w.weather = d["weather"][:80]
        for sp in d.get("spawn", [])[:6]:
            typ = sp.get("type")
            if typ not in w.catalog["items"]:
                continue
            near = (sp.get("near") or "").lower()
            pos = None
            if near in w.places:
                pos = w.places[near]["pos"]
            else:
                for s in w.survivors.values():
                    if near and (near in s.name.lower() or near == s.id):
                        pos = s.pos[:2]
            if pos is None:
                pos = w.places["wreck_rear"]["pos"]
            iid = w.new_item_id(typ)
            it = w.ensure_item(iid, typ)
            it.pos = (pos[0] + random.uniform(-4, 4), pos[1] + random.uniform(-4, 4), 0)
            sim.cmd(op="spawn_item", item=iid, type=typ, x=it.pos[0] * 100, y=it.pos[1] * 100)
        for ef in d.get("effects", [])[:8]:
            who = (ef.get("who") or "").lower()
            for s in w.survivors.values():
                if who in ("everyone", "all") or who in s.name.lower():
                    if ef.get("stat") in ("hunger", "thirst", "fatigue", "health", "morale"):
                        v = getattr(s, ef["stat"]) + max(-30, min(30, float(ef.get("delta", 0))))
                        setattr(s, ef["stat"], max(0.0, min(100.0, v)))
        for m in sim.minds.values():
            m.next_decision = time.time() + random.uniform(0, 4)
        sim.publish("director", {"status": "done", "narration": narration})

    def spawn_direct(self, typ, near):
        self.apply({"narration": "", "weather": "", "spawn": [{"type": typ, "near": near}], "effects": []})
