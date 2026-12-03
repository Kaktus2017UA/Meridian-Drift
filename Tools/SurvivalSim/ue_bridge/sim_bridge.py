"""Unreal Editor bridge for the Meridian Drift survival simulation.

Runs inside the editor's Python (started from Content/Python/init_unreal.py, or manually via ue_run). While a
Play-In-Editor session is active it:
  * spawns the AI survivors (Manny/Quinn + ABP_Unarmed) and drives them with the navmesh,
  * attaches / drops / transfers / spawns / destroys props, shows speech above heads and on screen,
  * keeps everyone on the ground (fall-through and stuck recovery),
  * follows the harness clock with the sun (day/night),
  * exchanges JSON with the harness (http://127.0.0.1:8765/bridge/sync) from a background thread.
All Unreal API calls happen on the game thread (slate post-tick callback)."""
import collections
import json
import math
import random
import threading
import time
import urllib.request
import uuid

import unreal

HARNESS = "http://127.0.0.1:8765"
GAME_MAP = "/Game/AlienPlanet/Maps/Lvl_AlienPlanet.Lvl_AlienPlanet"
try:
    STANDALONE = not unreal.SystemLibrary.is_editor() if hasattr(unreal.SystemLibrary, "is_editor") else False
except Exception:
    STANDALONE = False
if "-game" in unreal.SystemLibrary.get_command_line().lower():
    STANDALONE = True
SYNC_INTERVAL = 0.5
ARRIVE_CM = 160.0
AGENT_COLORS = {"mara": (1.0, 0.55, 0.55), "jonah": (0.5, 0.85, 0.5), "lena": (0.78, 0.62, 0.95),
                "viktor": (0.95, 0.72, 0.36), "player": (0.56, 0.83, 1.0)}
MESHES = {"manny": "/Game/Characters/Mannequins/Meshes/SKM_Manny_Simple",
          "quinn": "/Game/Characters/Mannequins/Meshes/SKM_Quinn_Simple"}
MATS = {("manny", 1): ["/Game/Characters/Mannequins/Materials/Manny/MI_Manny_01_New", "/Game/Characters/Mannequins/Materials/Manny/MI_Manny_02_New"],
        ("manny", 2): ["/Game/Characters/Mannequins/Materials/Manny/MI_Manny_02_New", "/Game/Characters/Mannequins/Materials/Manny/MI_Manny_01_New"],
        ("quinn", 1): ["/Game/Characters/Mannequins/Materials/Quinn/MI_Quinn_01", "/Game/Characters/Mannequins/Materials/Quinn/MI_Quinn_02"],
        ("quinn", 2): ["/Game/Characters/Mannequins/Materials/Quinn/MI_Quinn_02", "/Game/Characters/Mannequins/Materials/Quinn/MI_Quinn_01"]}
ABP = "/Game/Characters/Mannequins/Anims/Unarmed/ABP_Unarmed"


MOON_LUX = 450.0   # night-time light level (sun is 82000)


def log(*a):
    unreal.log("[SimBridge] " + " ".join(str(x) for x in a))


def wrap(text, n=38):
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > n:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return "\n".join(lines[:5])


def foreground_is_ours():
    """True when the active Windows window belongs to this Unreal process (game window or editor)."""
    try:
        import ctypes, os
        u = ctypes.windll.user32
        pid = ctypes.c_ulong()
        u.GetWindowThreadProcessId(u.GetForegroundWindow(), ctypes.byref(pid))
        return pid.value == os.getpid()
    except Exception:
        return True


def walk_anim_setup(ch):
    """AI path following moves without acceleration by default; ABP_Unarmed only plays the walk cycle when
    acceleration is non-zero, so survivors slid in their idle pose. Path acceleration fixes that."""
    try:
        ch.get_editor_property("character_movement").set_editor_property("max_walk_speed", 380.0)   # jog: the map is large
    except Exception as e:
        unreal.log_warning(f"[SimBridge] walk speed setup failed: {e}")
    try:
        cm = ch.get_editor_property("character_movement")
        np_ = cm.get_editor_property("nav_movement_properties")
        np_.set_editor_property("use_acceleration_for_paths", True)
        cm.set_editor_property("nav_movement_properties", np_)
        cm.set_editor_property("max_acceleration", 900.0)
        cm.set_editor_property("braking_deceleration_walking", 900.0)
    except Exception as e:
        unreal.log_warning(f"[SimBridge] walk anim setup failed: {e}")


class Agent:
    def __init__(self, aid, name, actor, ctrl, tag, bubble):
        self.id, self.name, self.actor, self.ctrl, self.tag, self.bubble = aid, name, actor, ctrl, tag, bubble
        self.goal = None          # (x, y) cm
        self.goal_actor = None    # actor id to walk to
        self.follow = None
        self.accept = ARRIVE_CM
        self.say_until = 0.0
        self.status = ""
        self.last_progress = time.time()
        self.last_dist = None
        self.steer = False
        self.retry = 0
        self.last_good = None
        self.dead = False


class Bridge:
    def __init__(self):
        self.lock = threading.Lock()
        self.inbox = collections.deque()
        self.results = []
        self.snapshot = {"pie": False}
        self.hour = None
        self.world = None
        self.session = None
        self.agents = {}
        self.items = {}
        self.pending_spawn = set()
        self.catalog = None
        self.agent_specs = None
        self.pool = {}
        self.mesh_cache = {}
        self.last_slow = 0.0
        self.running = True
        self.connected = False
        self.sun = None
        self.chat_out = []
        self.hud_status = {}
        self.log_lines = collections.deque(maxlen=6)
        self.log_dirty = True
        self.hud_widget = None
        self.chat_open = False
        self.help_visible = True
        self.keys = {}
        self.handle = unreal.register_slate_post_tick_callback(self.tick)
        threading.Thread(target=self.net_loop, daemon=True).start()
        log("started; waiting for Play-In-Editor and the harness at", HARNESS)

    def stop(self):
        self.running = False
        unreal.unregister_slate_post_tick_callback(self.handle)
        log("stopped")

    # ------------------------------------------------------------------ network (background thread)
    def net_loop(self):
        while self.running:
            try:
                if self.catalog is None:
                    cfg = json.loads(urllib.request.urlopen(HARNESS + "/bridge/config", timeout=3).read())
                    self.catalog = cfg["catalog"]
                    self.agent_specs = cfg["agents"]
                with self.lock:
                    payload = dict(self.snapshot)
                    payload["results"], self.results = self.results, []
                    outgoing, self.chat_out = self.chat_out, []
                for text in outgoing:
                    req = urllib.request.Request(HARNESS + "/api/chat", json.dumps({"text": text, "mode": "radio"}).encode(),
                                                 {"Content-Type": "application/json"})
                    urllib.request.urlopen(req, timeout=4).read()
                req = urllib.request.Request(HARNESS + "/bridge/sync", json.dumps(payload).encode(), {"Content-Type": "application/json"})
                resp = json.loads(urllib.request.urlopen(req, timeout=4).read())
                for c in resp.get("commands", []):
                    self.inbox.append(c)
                self.hour = resp.get("hour", self.hour)
                self.hud_status = resp.get("hud", self.hud_status)
                if not self.connected:
                    log("connected to harness")
                self.connected = True
            except Exception as e:
                if self.connected:
                    log("harness unreachable:", e)
                self.connected = False
            time.sleep(SYNC_INTERVAL)

    # ------------------------------------------------------------------ game thread
    def tick(self, dt):
        try:
            self._tick(dt)
        except Exception as e:  # keep the editor alive no matter what
            unreal.log_warning(f"[SimBridge] tick error: {e}")

    def find_world(self):
        """Play-In-Editor world in the editor; the loaded game map when running standalone (-game)."""
        if hasattr(unreal, "UnrealEditorSubsystem") and not STANDALONE:
            try:
                return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
            except Exception:
                pass
        w = unreal.find_object(None, GAME_MAP)
        if w and unreal.GameplayStatics.get_player_controller(w, 0):
            return w
        return None

    def _tick(self, dt):
        world = self.find_world()
        if world is None:
            if self.world is not None:
                log("Play session ended")
            self.world, self.agents, self.items = None, {}, {}
            with self.lock:
                self.snapshot = {"pie": False}
            return
        if world != self.world:
            self.begin_session(world)
        while self.inbox:
            c = self.inbox.popleft()
            try:
                self.apply(c)
            except Exception as e:
                unreal.log_warning(f"[SimBridge] command {c.get('op')} failed: {e}")
        now = time.time()
        self.update_agents(now)
        self.update_camera(dt, now)
        if now - self.last_slow > 0.25:
            self.last_slow = now
            self.update_sun()
            self.build_snapshot()
        for fn in (lambda: self.update_hud(now), lambda: self.input_watchdog(now), self.handle_keys, lambda: self.update_build(now)):   # UI problems must never stop the simulation
            try:
                fn()
            except Exception as e:
                if now - getattr(self, "_ui_err_t", 0) > 5:
                    self._ui_err_t = now
                    unreal.log_warning(f"[SimBridge] UI: {e}")

    def begin_session(self, world):
        self.world = world
        self.session = uuid.uuid4().hex[:8]
        self.agents, self.items, self.pending_spawn = {}, {}, set()
        self.hud_widget, self.chat_open, self.lost_focus_at = None, False, None
        for a in unreal.GameplayStatics.get_all_actors_with_tag(world, "SimItem"):
            iid = typ = None
            for t in a.tags:
                t = str(t)
                if t.startswith("sim_id:"):
                    iid = t[7:]
                elif t.startswith("sim_type:"):
                    typ = t[9:]
            if iid:
                self.items[iid] = (a, typ)
                self.make_movable(a)
        self.pool = {}
        for a in unreal.GameplayStatics.get_all_actors_with_tag(world, "SimPool"):
            typ = next((str(t)[9:] for t in a.tags if str(t).startswith("sim_type:")), None)
            if typ:
                self.pool.setdefault(typ, []).append(a)
        texts = {}
        for a in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.TextRenderActor):
            for t in a.tags:
                t = str(t)
                if t.startswith("sim_tag:") or t.startswith("sim_bubble:"):
                    kind, aid = t.split(":", 1)
                    texts[(kind, aid)] = a.get_editor_property("text_render")
        names = {a["id"]: a["name"] for a in (self.agent_specs or [])}
        for ch in unreal.GameplayStatics.get_all_actors_with_tag(world, "SimAgent"):
            aid = next((str(t)[10:] for t in ch.tags if str(t).startswith("sim_agent:")), None)
            if not aid:
                continue
            ctrl = ch.get_controller()
            if ctrl is None:
                ch.spawn_default_controller()
                ctrl = ch.get_controller()
            walk_anim_setup(ch)
            ag = Agent(aid, names.get(aid, aid), ch, ctrl, texts.get(("sim_tag", aid)), texts.get(("sim_bubble", aid)))
            ag.last_good = ch.get_actor_location()
            self.agents[aid] = ag
        self.begin_build(world)
        self.cams = {}
        for a in unreal.GameplayStatics.get_all_actors_with_tag(world, "SimCam"):
            name = next((str(t)[8:] for t in a.tags if str(t).startswith("sim_cam:")), None)
            if name:
                self.cams[name] = a
        self.view_mode, self.view_target, self.view_since, self.orbit = "auto", None, time.time(), 0.0
        self.cam_pos = None
        self.set_view(self.cams.get("follow") or self.cams.get("overview"), 0.0)   # start on the director shot
        self.sun = None
        for a in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.DirectionalLight):
            self.sun = a
        log(f"Play session {self.session}: {len(self.agents)} survivors, {len(self.items)} sim items, "
            f"{sum(len(v) for v in self.pool.values())} pooled props")

    # ------------------------------------------------------------------ helpers
    def ground(self, x, y, ignore=()):
        for dx in (0, 37, -53):
            h = unreal.SystemLibrary.line_trace_single(self.world, unreal.Vector(x + dx, y, 200000), unreal.Vector(x + dx, y, -200000),
                                                       unreal.TraceTypeQuery.ECC_VISIBILITY, False, list(ignore),
                                                       unreal.DrawDebugTrace.NONE, True)
            if h:
                return h.to_tuple()[4].z
        return None

    def make_movable(self, actor):
        root = actor.get_editor_property("root_component")
        if root:
            root.set_mobility(unreal.ComponentMobility.MOVABLE)

    def mesh_for(self, typ):
        if typ in self.mesh_cache:
            return self.mesh_cache[typ]
        folder = self.catalog["items"][typ]["mesh"]
        sm = None
        for f in (f"/Game/AlienPlanet/Props/{folder}_2k", f"/Game/AlienPlanet/Props/{folder}"):
            if unreal.EditorAssetLibrary.does_directory_exist(f):
                for p in unreal.EditorAssetLibrary.list_assets(f, recursive=True):
                    a = unreal.EditorAssetLibrary.load_asset(p)
                    if isinstance(a, unreal.StaticMesh):
                        sm = a
                        break
            if sm:
                break
        self.mesh_cache[typ] = sm
        return sm

    def actor_pos(self, aid):
        if aid == "player":
            p = unreal.GameplayStatics.get_player_pawn(self.world, 0)
            return p.get_actor_location() if p else None
        if aid in self.agents:
            return self.agents[aid].actor.get_actor_location()
        if aid in self.items:
            return self.items[aid][0].get_actor_location()
        return None

    def screen(self, text, color=(1, 1, 1), dur=8.0):
        unreal.SystemLibrary.print_string(self.world, text, True, False, unreal.LinearColor(*color, 1.0), dur)

    # ------------------------------------------------------------------ commands
    def apply(self, c):
        op = c["op"]
        if op == "spawn_agent":
            return self.spawn_agent(c)
        if op == "notify":
            col = c.get("color", "#ffffff").lstrip("#")
            rgb = tuple(int(col[i:i + 2], 16) / 255 for i in (0, 2, 4))
            self.add_log(c["text"])
            if self.hud_widget is None:
                return self.screen(c["text"], rgb, c.get("dur", 8))
            return
        if op == "view":
            return self.view(c)
        if op == "focus":
            if self.view_mode == "auto":
                self.view_target, self.view_since = c["agent"], time.time()
            return
        if op in ("spawn_item", "place_item", "destroy_item", "transfer"):
            return getattr(self, op)(c)
        if op in ("build", "node", "pack", "swing"):
            return getattr(self, "op_" + op)(c)
        if op == "light":
            return self.set_light(c["item"], c.get("on", False))
        ag = self.agents.get(c.get("agent"))
        if not ag or ag.dead:
            return
        if op == "move":
            self.move(ag, (c["x"], c["y"]))
        elif op == "move_actor":
            ag.goal_actor, ag.goal, ag.follow = c["target"], None, None
            ag.accept = c.get("accept", 220)
            self.start_move(ag)
        elif op == "follow":
            ag.follow, ag.goal, ag.goal_actor = c["target"], None, None
            ag.accept = 320
        elif op == "stop":
            ag.goal = ag.goal_actor = ag.follow = None
            ag.ctrl.stop_movement()
        elif op == "say":
            if ag.bubble:
                ag.bubble.set_text(wrap(c["text"]))
            ag.say_until = time.time() + c.get("dur", 6)
            col = AGENT_COLORS.get(ag.id, (1, 1, 1))
            if not c.get("nolog"):
                self.add_log(f"{ag.name}: {c['text']}")
            if self.hud_widget is None:
                self.screen(f"{ag.name}: {c['text']}", col, c.get("dur", 6) + 4)
            if self.view_mode == "auto" and time.time() - self.view_since > 4:
                self.view_target, self.view_since = ag.id, time.time()
        elif op == "status":
            ag.status = c.get("text", "")
            ag.tag.set_text(ag.name + ("\n" + ag.status if ag.status else ""))
        elif op == "attach":
            self.attach(ag, c["item"])
        elif op == "detach":
            self.detach(ag, c["item"])
        elif op == "die":
            ag.dead = True
            ag.ctrl.stop_movement()
            mesh = ag.actor.get_editor_property("mesh")
            mesh.set_collision_profile_name("Ragdoll")
            mesh.set_simulate_physics(True)
            ag.tag.set_text(ag.name + "\n(dead)")

    def spawn_agent(self, c):
        """Survivors are pre-placed in the level (Python cannot spawn actors at runtime); this only repositions."""
        ag = self.agents.get(c["agent"])
        if not ag:
            unreal.log_warning(f"[SimBridge] survivor {c['agent']} is not placed in the level; run ue_sim_actors.py")
            return
        if c.get("reposition"):
            z = self.ground(c["x"], c["y"], [ag.actor])
            if z is not None:
                ag.actor.set_actor_location_and_rotation(unreal.Vector(c["x"], c["y"], z + 100), ag.actor.get_actor_rotation(), False, True)

    def move(self, ag, xy):
        ag.goal, ag.goal_actor, ag.follow = xy, None, None
        ag.accept = ARRIVE_CM
        self.start_move(ag)

    def start_move(self, ag):
        ag.steer = False
        ag.retry = 0
        ag.last_progress = time.time()
        ag.last_dist = None
        tgt = self.goal_location(ag)
        if tgt is not None:
            self.nav_move(ag, tgt)

    def nav_move(self, ag, tgt):
        """Pathfind with the AI controller; fall back to straight steering when no navmesh path exists."""
        try:
            r = ag.ctrl.move_to_location(tgt, max(ag.accept * 0.6, 50.0), True, True, True, False, None, True)
            if r == unreal.PathFollowingRequestResult.FAILED:
                ag.steer = True
        except Exception as e:
            unreal.log_warning(f"[SimBridge] move_to_location failed: {e}")
            ag.steer = True

    def goal_location(self, ag):
        if ag.goal is not None:
            z = self.ground(ag.goal[0], ag.goal[1], [ag.actor]) or ag.actor.get_actor_location().z
            return unreal.Vector(ag.goal[0], ag.goal[1], z)
        tid = ag.goal_actor or ag.follow
        if tid:
            return self.actor_pos(tid)
        return None

    def attach(self, ag, iid):
        if iid not in self.items:
            return
        a, typ = self.items[iid]
        self.make_movable(a)
        a.set_actor_enable_collision(False)
        mesh = ag.actor.get_editor_property("mesh")
        a.attach_to_component(mesh, "hand_r", unreal.AttachmentRule.SNAP_TO_TARGET, unreal.AttachmentRule.KEEP_RELATIVE,
                              unreal.AttachmentRule.KEEP_WORLD, False)
        a.set_actor_relative_location(unreal.Vector(0, 8, 0), False, False)

    def detach(self, ag, iid):
        if iid not in self.items:
            return
        a, typ = self.items[iid]
        a.detach_from_actor(unreal.DetachmentRule.KEEP_WORLD, unreal.DetachmentRule.KEEP_WORLD, unreal.DetachmentRule.KEEP_WORLD)
        p = ag.actor.get_actor_location() + ag.actor.get_actor_forward_vector() * 70
        z = self.ground(p.x, p.y, [ag.actor, a])
        a.set_actor_location_and_rotation(unreal.Vector(p.x, p.y, (z if z is not None else p.z - 90) + 2), unreal.Rotator(0, 0, random.uniform(0, 360)), False, False)
        a.set_actor_enable_collision(True)

    def transfer(self, c):
        to = self.agents.get(c["to"])
        if to:
            if c["item"] in self.items:
                self.items[c["item"]][0].detach_from_actor(unreal.DetachmentRule.KEEP_WORLD, unreal.DetachmentRule.KEEP_WORLD, unreal.DetachmentRule.KEEP_WORLD)
            self.attach(to, c["item"])

    def spawn_item(self, c):
        iid, typ = c["item"], c["type"]
        if iid in self.items:
            return
        free = self.pool.get(typ) or []
        if not free:
            unreal.log_warning(f"[SimBridge] no pooled '{typ}' left for {iid}")
            return
        a = free.pop()
        z = self.ground(c["x"], c["y"], [a])
        a.set_actor_location_and_rotation(unreal.Vector(c["x"], c["y"], (z or 0) + 2), unreal.Rotator(0, 0, random.uniform(0, 360)), False, True)
        a.set_actor_hidden_in_game(False)
        a.set_actor_enable_collision(True)
        a.static_mesh_component.set_collision_profile_name("BlockAll" if not self.catalog["items"][typ].get("carry", True) else "OverlapAllDynamic")
        self.items[iid] = (a, typ)

    def place_item(self, c):
        if c["item"] in self.items:
            a = self.items[c["item"]][0]
            z = self.ground(c["x"], c["y"], [a])
            a.set_actor_location(unreal.Vector(c["x"], c["y"], (z or 0) + 2), False, False)

    def destroy_item(self, c):
        if c["item"] in self.items:
            self.set_light(c["item"], False)
            a, typ = self.items.pop(c["item"])
            a.detach_from_actor(unreal.DetachmentRule.KEEP_WORLD, unreal.DetachmentRule.KEEP_WORLD, unreal.DetachmentRule.KEEP_WORLD)
            a.set_actor_hidden_in_game(True)
            a.set_actor_enable_collision(False)
            a.set_actor_location(a.get_actor_location() - unreal.Vector(0, 0, 3000), False, True)
            self.pool.setdefault(typ, []).insert(0, a)   # recycle: eaten food, burnt wood etc. can be spawned again

    def set_light(self, iid, on):
        """Floodlights and lanterns carry an attached PointLight (placed by ue_survival_kit.py)."""
        if iid not in self.items:
            return
        a = self.items[iid][0]
        for child in a.get_attached_actors():
            if isinstance(child, unreal.PointLight):
                child.get_editor_property("point_light_component").set_visibility(on)
                child.set_actor_hidden_in_game(not on)

    # ------------------------------------------------------------------ building, resource nodes, carried material, swings
    def begin_build(self, world):
        tag = lambda a, k: next((str(t)[len(k):] for t in a.tags if str(t).startswith(k)), None)
        find = lambda t: unreal.GameplayStatics.get_all_actors_with_tag(world, t)
        self.parts, self.piles, self.build_lights = {}, {}, {}
        for a in find("SimBuild"):
            t = a.get_actor_transform()
            self.parts.setdefault(tag(a, "sim_build:"), []).append(
                [int(tag(a, "sim_part:") or 0), a, t.translation.z, False, "sim_flame" in [str(x) for x in a.tags]])
            a.set_actor_hidden_in_game(True)
            a.set_actor_enable_collision(False)
        for v in self.parts.values():
            v.sort(key=lambda p: p[0])
        for a in find("SimPile"):
            self.piles.setdefault((tag(a, "sim_build:"), tag(a, "sim_res:")), []).append((int(tag(a, "sim_part:")), a))
            a.set_actor_hidden_in_game(True)
        for a in find("SimBuildLight"):
            self.build_lights[tag(a, "sim_build:")] = a
        self.nodes, self.stumps, self.anims, self.pack_props, self.swings = {}, {}, [], {}, {}
        for a in find("SimNode"):
            self.nodes[tag(a, "sim_node:")] = {"a": a, "type": tag(a, "node_type:"), "rot": a.get_actor_rotation(),
                                               "loc": a.get_actor_location(), "scale": a.get_actor_scale3d()}
        for a in find("SimStump"):
            self.stumps[tag(a, "sim_node:")] = a
            a.set_actor_hidden_in_game(True)
        self.anims_later = []
        self.swing_anims = [x for x in (unreal.load_asset(f"/Game/Characters/Mannequins/Anims/Unarmed/Attack/MM_Attack_0{i}") for i in (1, 2, 3)) if x]

    def op_build(self, c):
        pk, parts = c["project"], self.parts.get(c["project"], [])
        if not parts:
            return
        top = max(p[0] for p in parts) + 1
        shown = top if c.get("done") else int(round(c["frac"] * (top - 1)))      # the last part (fire, lamp, plants) marks completion
        k = 0
        for p in parts:
            want = p[0] < shown
            if want and not p[3]:
                a = p[1]
                a.set_actor_hidden_in_game(False)
                if not p[4] and str(a.static_mesh_component.get_collision_profile_name()) != "NoCollision":
                    a.set_actor_enable_collision(True)
                if not c.get("instant"):
                    self.anims.append({"kind": "rise", "a": a, "z": p[2], "t0": time.time() + 0.35 * k, "dur": 1.1})
                    k += 1
            elif not want and p[3]:
                p[1].set_actor_hidden_in_game(True)
                p[1].set_actor_enable_collision(False)
            p[3] = want
        lt = self.build_lights.get(pk)
        if lt:
            lt.get_editor_property("point_light_component").set_visibility(bool(c.get("done")))
        for (p2, res), lst in self.piles.items():
            if p2 == pk:
                have, cost = c.get("stock", {}).get(res, 0), max(1, c.get("cost", {}).get(res, 1))
                # the pile grows with deliveries and shrinks as it is built in
                n = 0 if c.get("done") else math.ceil(3 * have / cost * (1 - 0.9 * c["frac"])) if have else 0
                for i, a in lst:
                    a.set_actor_hidden_in_game(i >= n)

    def op_node(self, c):
        n, stump = self.nodes.get(c["node"]), self.stumps.get(c["node"])
        if not n:
            return
        a = n["a"]
        if c["state"] == "back":
            a.set_actor_location_and_rotation(n["loc"], n["rot"], False, True)
            a.set_actor_scale3d(n["scale"])
            a.set_actor_hidden_in_game(False)
            a.set_actor_enable_collision(True)
            if stump:
                stump.set_actor_hidden_in_game(True)
            return
        a.set_actor_enable_collision(False)
        if stump:
            stump.set_actor_hidden_in_game(False)
        if c.get("instant"):
            return a.set_actor_hidden_in_game(True)
        yaw = math.degrees(math.atan2(n["loc"].y - c.get("y", 0), n["loc"].x - c.get("x", 0)))      # fall away from the cutter
        self.anims.append({"kind": "fell" if n["type"] == "tree" else "shrink", "a": a, "n": n, "yaw": yaw, "t0": time.time(),
                           "dur": 2.0 if n["type"] == "tree" else 0.8})

    def op_pack(self, c):
        ag = self.agents.get(c["agent"])
        if not ag:
            return
        old = self.pack_props.pop(ag.id, None)
        if old:
            old[0].detach_from_actor(unreal.DetachmentRule.KEEP_WORLD, unreal.DetachmentRule.KEEP_WORLD, unreal.DetachmentRule.KEEP_WORLD)
            old[0].set_actor_hidden_in_game(True)
            self.pool.setdefault("res_" + old[1], []).append(old[0])
        free = self.pool.get("res_" + c["res"]) if c.get("res") else None
        if free:
            a = free.pop()
            mesh = ag.actor.get_editor_property("mesh")
            a.attach_to_component(mesh, "", unreal.AttachmentRule.SNAP_TO_TARGET, unreal.AttachmentRule.KEEP_WORLD,
                                  unreal.AttachmentRule.KEEP_WORLD, False)
            # mesh space: +Y is forward, so the load sits flat against the back
            a.set_actor_relative_location(unreal.Vector(0, -30, 122), False, False)
            a.set_actor_relative_rotation(unreal.Rotator(roll=90 if c["res"] == "scrap" else 0, pitch=0, yaw=0), False, False)
            a.set_actor_hidden_in_game(False)
            self.pack_props[ag.id] = (a, c["res"])

    def op_swing(self, c):
        ag = self.agents.get(c["agent"])
        if ag and not ag.dead:
            self.swings[ag.id] = {"until": time.time() + c["secs"], "next": 0.0, "x": c["x"], "y": c["y"], "node": c.get("node")}

    def update_build(self, now):
        for sid, sw in list(self.swings.items()):
            ag = self.agents.get(sid)
            if not ag or ag.dead or now > sw["until"] or ag.goal or ag.goal_actor:
                self.swings.pop(sid, None)
                continue
            if now >= sw["next"]:
                sw["next"] = now + 1.35
                p = ag.actor.get_actor_location()
                ag.actor.set_actor_rotation(unreal.Rotator(0, 0, math.degrees(math.atan2(sw["y"] - p.y, sw["x"] - p.x))), False)
                ai = ag.actor.get_editor_property("mesh").get_anim_instance()
                if ai and self.swing_anims:
                    ai.set_root_motion_mode(unreal.RootMotionMode.IGNORE_ROOT_MOTION)     # swing on the spot, no lunging
                    ai.play_slot_animation_as_dynamic_montage(random.choice(self.swing_anims[:2]), "DefaultSlot", 0.12, 0.2, 0.95, 1)
                n = self.nodes.get(sw["node"])
                if n:
                    self.anims.append({"kind": "shake", "a": n["a"], "n": n, "t0": now + 0.45, "dur": 0.45})
        keep = []
        for an in self.anims:
            k = (now - an["t0"]) / an["dur"]
            if k < 0:
                if an["kind"] == "rise":
                    p = an["a"].get_actor_location()
                    an["a"].set_actor_location(unreal.Vector(p.x, p.y, an["z"] - 260), False, True)
                keep.append(an)
                continue
            e = min(1.0, k)
            a = an["a"]
            if an["kind"] == "rise":
                p = a.get_actor_location()
                a.set_actor_location(unreal.Vector(p.x, p.y, an["z"] - 260 * (1 - e) ** 2), False, True)
            elif an["kind"] == "shake":
                r = an["n"]["rot"]
                w = 2.2 * math.sin(k * 25) * (1 - e)
                a.set_actor_rotation(unreal.Rotator(roll=r.roll + w, pitch=r.pitch + w, yaw=r.yaw), True)
            elif an["kind"] == "fell":
                ang = 86 * e * e
                q = unreal.MathLibrary.rotator_from_axis_and_angle(unreal.Vector(-math.sin(math.radians(an["yaw"])), math.cos(math.radians(an["yaw"])), 0), ang)
                a.set_actor_rotation(unreal.MathLibrary.compose_rotators(an["n"]["rot"], q), True)
            elif an["kind"] == "shrink":
                s = an["n"]["scale"]
                f = max(0.02, 1 - e)
                a.set_actor_scale3d(unreal.Vector(s.x * f, s.y * f, s.z * f))
            if k < 1:
                keep.append(an)
            elif an["kind"] == "shrink":
                a.set_actor_hidden_in_game(True)
            elif an["kind"] == "fell":
                self.anims_later.append((now + 8, a))
        self.anims = keep
        for t, a in list(self.anims_later):
            if now > t:
                a.set_actor_hidden_in_game(True)
                self.anims_later.remove((t, a))
        for pk, lt in self.build_lights.items():       # fire flicker / beacon blink
            lc = lt.get_editor_property("point_light_component")
            if lc.is_visible():
                lc.set_intensity(90000.0 * (0.8 + 0.2 * math.sin(now * 11) * math.sin(now * 7.3)) if pk == "camp" else (60000.0 if int(now) % 2 else 2000.0))
        for p in self.parts.get("camp", []):
            if p[4] and p[3]:
                s = 1.0 + 0.22 * math.sin(now * 9 + p[2] + hash(p[1].get_name()) % 7)
                q = p[1].get_actor_scale3d()
                p[1].set_actor_scale3d(unreal.Vector(q.x, q.y, 1.15 * s))

    # ------------------------------------------------------------------ per-frame agent update
    def update_agents(self, now):
        cam = unreal.GameplayStatics.get_player_camera_manager(self.world, 0)
        cam_loc = cam.get_camera_location() if cam else None
        for ag in self.agents.values():
            a = ag.actor
            loc = a.get_actor_location()
            # billboards face the camera
            if cam_loc:
                yaw = math.degrees(math.atan2(cam_loc.y - loc.y, cam_loc.x - loc.x))
                rot = unreal.Rotator(0, 0, yaw)
                for tc in (ag.tag, ag.bubble):
                    if tc:
                        tc.set_world_rotation(rot, False, False)
            if ag.say_until and now > ag.say_until and ag.bubble:
                ag.bubble.set_text("")
                ag.say_until = 0
            if ag.dead:
                continue
            # keep everyone on the ground
            cm = a.get_editor_property("character_movement")
            if loc.z < -50000 or (cm.is_falling() and now - ag.last_progress > 6):
                self.recover(ag)
                continue
            if cm.is_moving_on_ground():
                ag.last_good = loc
            # movement goals
            tgt = self.goal_location(ag)
            if tgt is None:
                continue
            d = math.hypot(tgt.x - loc.x, tgt.y - loc.y)
            if ag.follow:
                if d > ag.accept * 1.6 and now - ag.last_progress > 1.0:
                    self.nav_move(ag, tgt)
                    ag.last_progress = now
                continue
            if d <= ag.accept:
                ag.ctrl.stop_movement()
                kind = "actor" if ag.goal_actor else "pos"
                ag.goal = ag.goal_actor = None
                self.result(ag.id, "move", "arrived", kind)
                continue
            if ag.last_dist is None or d < ag.last_dist - 30:
                ag.last_dist = d
                ag.last_progress = now
            if ag.goal_actor and int(now * 2) % 4 == 0:
                self.nav_move(ag, tgt)
            if ag.steer:
                dirv = unreal.Vector(tgt.x - loc.x, tgt.y - loc.y, 0)
                dirv = dirv / max(dirv.length(), 1)
                if ag.retry >= 3:            # blocked: sidestep, alternating left and right, then try again
                    t = math.radians(75 if ag.retry % 2 else -75)
                    dirv = unreal.Vector(dirv.x * math.cos(t) - dirv.y * math.sin(t), dirv.x * math.sin(t) + dirv.y * math.cos(t), 0)
                a.add_movement_input(dirv, 1.0, False)
            if now - ag.last_progress > 3.0:
                ag.retry += 1
                ag.last_progress = now
                if ag.retry == 1:
                    self.nav_move(ag, tgt)
                elif ag.retry == 2:
                    ag.steer = True          # no navmesh path: walk straight, collisions still apply
                elif ag.retry in (4, 6):     # moved sideways: the path may be clear now
                    ag.steer = False
                    self.nav_move(ag, tgt)
                elif ag.retry in (3, 5, 7):
                    ag.steer = True
                elif ag.retry >= 8:
                    ag.ctrl.stop_movement()
                    ag.goal = ag.goal_actor = None
                    ag.steer = False
                    self.result(ag.id, "move", "stuck")

    # ------------------------------------------------------------------ cameras (operator = Earth watching through drones)
    def set_view(self, actor, blend=0.8):
        pc = unreal.GameplayStatics.get_player_controller(self.world, 0)
        if pc and actor:
            pc.set_view_target_with_blend(actor, blend, unreal.ViewTargetBlendFunction.VT_BLEND_EASE_IN_OUT, 2.0, False)

    def view(self, c):
        mode = c.get("mode", "free")
        self.view_mode, self.view_since = mode, time.time()
        if mode == "free":
            self.set_view(unreal.GameplayStatics.get_player_pawn(self.world, 0))
        elif mode == "cam":
            self.set_view(self.cams.get(c.get("cam")))
        elif mode in ("follow", "auto"):
            self.view_target = c.get("target") or self.view_target or next(iter(self.agents), None)
            self.cam_pos = None
            self.set_view(self.cams.get("follow"), 0.6)

    CAM_RADIUS = 35.0

    def cam_hit(self, a, b, ignore):
        """Sphere sweep on the camera channel; returns the blocking HitResult or None."""
        try:
            return unreal.SystemLibrary.sphere_trace_single(self.world, a, b, self.CAM_RADIUS, unreal.TraceTypeQuery.ECC_CAMERA,
                                                            True, ignore, unreal.DrawDebugTrace.NONE, True)
        except Exception:
            return unreal.SystemLibrary.line_trace_single(self.world, a, b, unreal.TraceTypeQuery.ECC_CAMERA, True,
                                                          ignore, unreal.DrawDebugTrace.NONE, True)

    def orbit_point(self, p, head, ang, ignore, r=560.0):
        want = unreal.Vector(p.x + math.cos(ang) * r, p.y + math.sin(ang) * r, p.z + 190)
        gz = self.ground(want.x, want.y, ignore)
        if gz is not None and want.z < gz + 160:
            want.z = gz + 160
        hit = self.cam_hit(head, want, ignore)
        if not hit:
            return want, True
        return self.clamp_to_clear(head, want, ignore, hit), False

    def clamp_to_clear(self, head, pos, ignore, hit=None):
        hit = hit or self.cam_hit(head, pos, ignore)
        if not hit:
            return pos
        t = hit.to_tuple()
        if t[1]:   # sweep started inside geometry (survivor pressed against the hull): no usable answer
            return pos
        hp = t[4]
        dv = unreal.Vector(pos.x - head.x, pos.y - head.y, pos.z - head.z)
        ln = max(dv.length(), 1.0)
        back = max(0.0, (hp - head).length() - 40.0) / ln
        return unreal.Vector(head.x + dv.x * back, head.y + dv.y * back, head.z + dv.z * back)

    def update_camera(self, dt, now):
        if self.view_mode not in ("follow", "auto"):
            return
        cam = self.cams.get("follow")
        if not cam or not self.agents:
            return
        if self.view_mode == "auto" and (self.view_target not in self.agents or now - self.view_since > 22):
            alive = [k for k, a in self.agents.items() if not a.dead] or list(self.agents)
            cur = alive.index(self.view_target) if self.view_target in alive else -1
            self.view_target, self.view_since = alive[(cur + 1) % len(alive)], now
            self.cam_pos = None
        ag = self.agents.get(self.view_target)
        if not ag:
            return
        self.orbit += dt * 0.12
        p = ag.actor.get_actor_location()
        head = unreal.Vector(p.x, p.y, p.z + 70)
        ignore = [x.actor for x in self.agents.values()]
        want, clear = self.orbit_point(p, head, self.orbit, ignore)
        if not clear:
            # the wreck (or a rock/tree) is in the way: jump the orbit to the nearest clear angle around the survivor
            for step in range(1, 12):
                for sgn in (1, -1):
                    ang = self.orbit + sgn * step * math.pi / 12
                    cand, ok = self.orbit_point(p, head, ang, ignore)
                    if ok:
                        self.orbit, want, clear = ang, cand, True
                        break
                if clear:
                    break
        if self.cam_pos is None:
            self.cam_pos = want
        a = min(1.0, dt * 2.0)
        self.cam_pos = unreal.Vector(self.cam_pos.x + (want.x - self.cam_pos.x) * a, self.cam_pos.y + (want.y - self.cam_pos.y) * a,
                                     self.cam_pos.z + (want.z - self.cam_pos.z) * a)
        # final guard on the smoothed position: while swinging round, never let the camera pass into the hull
        self.cam_pos = self.clamp_to_clear(head, self.cam_pos, ignore)
        d = unreal.Vector(p.x - self.cam_pos.x, p.y - self.cam_pos.y, p.z + 40 - self.cam_pos.z)
        rot = unreal.Rotator(roll=0, pitch=math.degrees(math.atan2(d.z, math.hypot(d.x, d.y))), yaw=math.degrees(math.atan2(d.y, d.x)))
        cam.set_actor_location_and_rotation(self.cam_pos, rot, False, True)

    # ------------------------------------------------------------------ in-game HUD: chat log, transmit box, hotkeys
    def add_log(self, line):
        line = line.replace("INCOMING UPLINK - ", ">> ").replace("EARTH UPLINK - ", "EARTH: ")
        self.log_lines.append(line if len(line) <= 175 else line[:172] + "...")
        self.log_dirty = True

    def key(self, name):
        if name not in self.keys:
            k = unreal.Key()
            for attempt in (lambda: k.set_editor_property("key_name", name),
                            lambda: k.set_editor_property("KeyName", name),
                            lambda: k.import_text(f'(KeyName="{name}")')):
                try:
                    attempt()
                    break
                except Exception:
                    continue
            self.keys[name] = k
        return self.keys[name]

    def update_hud(self, now):
        pc = unreal.GameplayStatics.get_player_controller(self.world, 0)
        if not pc:
            return
        if self.hud_widget is None:
            huds = unreal.GameplayStatics.get_all_actors_of_class(self.world, unreal.HUD)
            hud = huds[0] if huds else None
            w = hud.get_editor_property("UplinkWidget") if hud else None
            if not w:
                return
            self.hud_widget = w
            self.w_log = w.get_editor_property("Log")
            self.w_input = w.get_editor_property("Input")
            self.w_help = w.get_editor_property("Help")
            self.w_status = w.get_editor_property("Status")
            self.w_input.on_text_committed.add_callable(self.on_commit)
            # the box is light grey but its text inherited the panel's white: make typed text dark and readable
            self.w_input.set_foreground_color(unreal.LinearColor(0.02, 0.04, 0.09, 1.0))
            # re-focusing after Alt+Tab must not select (and then overwrite) a half-typed message
            self.w_input.set_editor_property("select_all_text_when_focused", False)
            self.log_dirty = True
            log("HUD ready")
        if self.log_dirty:
            self.log_dirty = False
            self.w_log.set_text("\n".join(self.log_lines) or "Uplink standing by.")
        if int(now * 2) % 2 == 0:
            st = self.hud_status or {}
            names = {"free": "FREE DRONE", "auto": "DIRECTOR", "cam": "FIXED CAM", "follow": "FOLLOW"}
            cam = names.get(self.view_mode, self.view_mode.upper())
            if self.view_mode in ("follow", "auto") and self.view_target in self.agents:
                cam += " - " + self.agents[self.view_target].name
            lines = [st.get("clock", ""), f"CAMERA: {cam}"]
            if st.get("calls_waiting"):
                lines.append(f"INCOMING CALLS: {st['calls_waiting']}  (press T to answer)")
            if st.get("rescue_h") is not None:
                lines.append("RESCUE ETA: " + ("LANDED" if st["rescue_h"] <= 0 else f"{st['rescue_h']:.1f} h"))
            self.w_status.set_text("\n".join(l for l in lines if l))

    def open_chat(self):
        pc = unreal.GameplayStatics.get_player_controller(self.world, 0)
        if not self.hud_widget or not pc:
            return
        self.chat_open = True
        unreal.WidgetLibrary.set_input_mode_ui_only_ex(pc, self.w_input, unreal.MouseLockMode.DO_NOT_LOCK, True)
        self.w_input.set_keyboard_focus()
        pc.set_editor_property("show_mouse_cursor", True)

    def close_chat(self):
        pc = unreal.GameplayStatics.get_player_controller(self.world, 0)
        self.chat_open = False
        if pc:
            unreal.WidgetLibrary.set_input_mode_game_only(pc, True)
            pc.set_editor_property("show_mouse_cursor", False)

    def on_commit(self, text, method):
        text = str(text).strip()
        if method == unreal.TextCommit.ON_ENTER:
            if text:
                with self.lock:
                    self.chat_out.append(text)
            self.w_input.set_text("")
            self.close_chat()
        elif method == unreal.TextCommit.ON_CLEARED:
            self.w_input.set_text("")
            self.close_chat()

    def input_watchdog(self, now):
        """Keep keyboard/mouse usable across Alt+Tab and stray clicks.
        Switching windows takes keyboard focus away from the transmit box while the chat is still 'open' (UI-only input),
        which left the game deaf to every key. On return: re-focus the box if a message is half-typed, otherwise go back
        to game controls. Also never let the box keep focus while the chat is closed."""
        if not self.hud_widget or not self.world:
            return
        fg = foreground_is_ours()
        regained = fg and not getattr(self, "was_fg", True)
        self.was_fg = fg
        if not fg:
            self.lost_focus_at = None
            return
        has_focus = self.w_input.has_keyboard_focus()
        if self.chat_open:
            if regained or not has_focus:
                if self.lost_focus_at is None and not regained:
                    self.lost_focus_at = now          # give a click on the box a moment to settle
                    return
                if regained or now - self.lost_focus_at > 0.3:
                    self.lost_focus_at = None
                    if str(self.w_input.get_text()).strip():
                        self.open_chat()              # keep the half-typed message, focus back in the box
                    else:
                        self.close_chat()             # nothing typed: return to flying the drone
            else:
                self.lost_focus_at = None
        elif has_focus or (regained and STANDALONE):
            self.close_chat()                         # game controls + captured mouse again

    def handle_keys(self):
        if self.chat_open or not self.world:
            return
        pc = unreal.GameplayStatics.get_player_controller(self.world, 0)
        if not pc:
            return
        hit = lambda n: pc.was_input_key_just_pressed(self.key(n))
        if hit("T") or hit("Enter"):
            return self.open_chat()
        order = list(self.agents.keys())
        if hit("One"):
            self.take_drone(pc)
        elif hit("Two"):
            self.view({"mode": "auto"})
        elif hit("H") and self.hud_widget:
            self.help_visible = not self.help_visible
            self.w_help.set_visibility(unreal.SlateVisibility.HIT_TEST_INVISIBLE if self.help_visible else unreal.SlateVisibility.COLLAPSED)
        for i, k in enumerate(("Three", "Four", "Five", "Six")):
            if hit(k) and i < len(order):
                self.view({"mode": "follow", "target": order[i]})
        for k, cam in (("Seven", "overview"), ("Eight", "wreck"), ("Nine", "lake"), ("Zero", "cargo")):
            if hit(k):
                self.view({"mode": "cam", "cam": cam})
        if self.view_mode != "free" and any(pc.is_input_key_down(self.key(k)) for k in ("W", "A", "S", "D", "E", "Q", "SpaceBar")):
            self.take_drone(pc)
        pawn = unreal.GameplayStatics.get_player_pawn(self.world, 0)
        if pawn and self.view_mode == "free":
            mv = pawn.get_movement_component()
            if mv:
                fast = pc.is_input_key_down(self.key("LeftShift"))
                want = 7000.0 if fast else 2600.0
                if abs(mv.get_editor_property("max_speed") - want) > 1:
                    mv.set_editor_property("max_speed", want)

    def take_drone(self, pc):
        """Hand control to the free drone, starting from whatever the current camera is looking at."""
        pawn = unreal.GameplayStatics.get_player_pawn(self.world, 0)
        cm = pc.get_editor_property("player_camera_manager")
        if pawn and cm and self.view_mode != "free":
            pawn.set_actor_location(cm.get_camera_location(), False, True)
            pc.set_control_rotation(cm.get_camera_rotation())
        self.view({"mode": "free"})

    def recover(self, ag):
        p = ag.last_good or ag.actor.get_actor_location()
        z = self.ground(p.x, p.y, [ag.actor])
        if z is not None:
            ag.actor.set_actor_location_and_rotation(unreal.Vector(p.x, p.y, z + 100), ag.actor.get_actor_rotation(), False, True)
            log("recovered", ag.name, "to ground")
        ag.last_progress = time.time()

    def result(self, aid, op, status, kind=""):
        with self.lock:
            self.results.append({"agent": aid, "op": op, "status": status, "kind": kind})

    # ------------------------------------------------------------------ sun follows the simulation clock
    def update_sun(self):
        if self.hour is None or not self.sun:
            return
        h = self.hour
        lc = self.sun.light_component
        if getattr(self, "sun_base", None) is None:
            self.sun_base = (lc.intensity, lc.light_color)
        elev = 62.0 * math.sin(math.pi * (h - 6.0) / 12.0)       # +62 at noon, below horizon at night
        if elev >= 0:
            pitch = -max(elev, -12.0)
            yaw = 52.0 + (h - 12.0) * 13.0
            if getattr(self, "moon_on", True):
                self.moon_on = False
                lc.set_atmosphere_sun_light(True)
                lc.set_intensity(self.sun_base[0])
                c = self.sun_base[1]
                lc.set_light_color(unreal.LinearColor(c.r / 255, c.g / 255, c.b / 255, 1.0), True)
        else:
            # night: the same light becomes the two moons (dim, bluish, high), kept out of the sky atmosphere
            # so the sky stays dark; fades in over the first hour after sunset
            pitch = -38.0
            yaw = 200.0 + ((h - 18.0) % 24) * 6.0
            fade = min(1.0, -elev / 12.0)
            if not getattr(self, "moon_on", False):
                self.moon_on = True
                lc.set_atmosphere_sun_light(False)
                lc.set_light_color(unreal.LinearColor(0.55, 0.68, 1.0, 1.0), True)
            lc.set_intensity(MOON_LUX * fade)
        self.sun.set_actor_rotation(unreal.Rotator(roll=0, pitch=pitch, yaw=yaw), False)

    # ------------------------------------------------------------------ snapshot for the harness
    def build_snapshot(self):
        pl = unreal.GameplayStatics.get_player_pawn(self.world, 0)
        snap = {"pie": True, "standalone": STANDALONE, "session": self.session, "spawning": {k: True for k in self.pending_spawn}}
        if pl:
            p = pl.get_actor_location()
            snap["player"] = {"pos": [p.x, p.y, p.z], "yaw": pl.get_actor_rotation().yaw}
        snap["agents"] = []
        for ag in self.agents.values():
            p = ag.actor.get_actor_location()
            snap["agents"].append({"id": ag.id, "pos": [p.x, p.y, p.z], "dead": ag.dead})
        snap["nodes"] = [{"id": k, "type": n["type"], "pos": [n["loc"].x, n["loc"].y]} for k, n in getattr(self, "nodes", {}).items()]
        snap["items"] = []
        for iid, (a, typ) in list(self.items.items()):
            try:
                p = a.get_actor_location()
            except Exception:
                self.items.pop(iid, None)
                continue
            snap["items"].append({"id": iid, "type": typ, "pos": [p.x, p.y, p.z]})
        with self.lock:
            self.snapshot = snap


def start():
    old = getattr(unreal, "_sim_bridge", None)
    if old:
        old.stop()
    unreal._sim_bridge = Bridge()
    return unreal._sim_bridge


def stop():
    old = getattr(unreal, "_sim_bridge", None)
    if old:
        old.stop()
        unreal._sim_bridge = None
