"""Closed-loop home: a person with a watch, a mobile robot, an arm and devices whose only
link to Home Assistant is the radio.

The physics (floor plan, A*, LiDAR, camera, UR5e kinematics, wheel and joint motion) is the
`iort` package of semantic-communication-v2, unchanged. What is new here: nobody follows a
script. An agent acts only on what its receiver accepted, Home Assistant decides everything,
and the person walks between rooms as the real CASAS sensors say the resident did.
"""

import math

import numpy as np
from iort import arm as K
from iort.sim import DT, OBJECTS, Arm, Climate, Person, Plug, Robot, Sim, Switch, r

from episodes import room as room_of_sensor

ROOMS = ("living", "kitchen", "hall", "bedroom", "bathroom")
COUNTER = ("cup", "mug", "bottle", "pillbox")
LOOSE = ("keys", "glasses", "phone", "remote", "book")
SPOTS = {"sofa": "living", "table": "kitchen", "bed": "bedroom", "shelf": "bedroom", "sink": "bathroom"}
# Types Home Assistant reacts to; the rest is periodic telemetry (never retransmitted).
COORD = {"iot", "intent", "ack", "fall", "task", "sensor", "notify"}
LIMIT, QUIET = 420.0, 60.0


def uniq(seed, *k):
    return np.random.default_rng([seed, *k])


class World(Sim):
    def __init__(self, spec, home_seed, net):
        super().__init__(np.random.default_rng(home_seed), 0)  # floor plan: one per real home
        from datetime import datetime, timezone
        self.epoch_ms = int(datetime.fromisoformat(spec["t0"].replace("Z", "")).replace(tzinfo=timezone.utc).timestamp() * 1000)
        self.rng = rng = np.random.default_rng([spec["seed"], 1])
        self.draw = np.random.default_rng([spec["seed"], 2])  # person's decisions: same for every system
        self.spec, self.net, self.act = spec, net, spec["activity"]
        self.todo, self.done_at, self.last_event = [], None, 0.0
        self.points = {k: self.home.random_point(k, 0.7) for k in ROOMS}
        self.d = {k: float(self.draw.uniform(a, b)) for k, (a, b) in dict(
            ask=(1, 4), take=(3, 8), pill=(3, 10), close=(4, 12), cancel=(4, 15), answer=(3, 8), enter=(3, 6), boil=(60, 110)).items()}
        self.person = p = Person(self, "p1", "watch-1", self.points[spec["room"]], int(self.draw.integers(60, 92)))
        self.people, self.room_goal = [p], spec["room"]
        self.robot = Bot(self, "tb-1", self.home.places["dock"])
        self.arm = Hand(self, "arm-1")
        a = self.arm
        along, back = np.array([-math.sin(a.yaw), math.cos(a.yaw)]), -np.array([math.cos(a.yaw), math.sin(a.yaw)])
        off = self.draw.permutation([-0.55, -0.35, 0.35, 0.55])
        for i, cls in enumerate(COUNTER):
            xy = a.base[:2] + along * off[i] + back * self.draw.uniform(0, 0.12)
            self.objects[cls] = {"cls": cls, "pos": (xy[0], xy[1], 0.95), "on": "counter"}
        xy = a.base[:2] + along * 0.15 + back * 0.05
        self.kettle_spot = (xy[0], xy[1], 0.95)
        for cls in LOOSE:
            s = str(self.draw.choice(list(SPOTS)))
            px, py = self.home.places[s]
            self.objects[cls] = {"cls": cls, "pos": (px, py, 0.5), "on": SPOTS[s]}
        self.devices = [Kettle(self), Device(self, "lock-front", "locked", True, "hall"), Device(self, "door-front", "open", False, "hall"),
                        Device(self, "bell-front", "ring", False, "hall"), Device(self, "pillbox", "open", False, "kitchen")]
        self.devices += [Climate(self, k) for k in ROOMS]
        self.dev = {d.id: d for d in self.devices}
        self.out = {"notified": [], "unlocked": False, "guest_in": False, "said": False, "near": False, "caregiver": [],
                    "opened": False, "boiled": False, "asked_ok": False, "cancelled": False}
        self.real = [tuple(e) for e in spec["events"]]
        if self.act == "fall":  # the real resident did not fall: their later motion would contradict the fall
            self.real = [e for e in self.real if "temperature" in e[1]["payload"] or "illuminance" in e[1]["payload"]]
        self.after(self.d["ask"], self.begin)

    # ---- plumbing
    def after(self, s, f, *a):
        self.todo.append((self.t + s, len(self.todo), f, a))

    def publish(self, src, kind, body, dst=None):
        dev = body.get("dev") if src == "hub-zb" else None
        src = dev or src  # each device has its own radio here; there is no wired Zigbee hub
        key = (src, kind)
        self.seq[key] = self.seq.get(key, int(self.rng.integers(0, 50000))) + 1
        hdr = {"src": src, "seq": self.seq[key], "t": self.now_ms()}
        if dst:
            hdr["dst"] = dst
        self.net.up(src, kind, {"hdr": hdr, kind: body})

    def command(self, dst, kind, body):
        """Home Assistant -> agent, already charged and delivered by the network layer."""
        self.last_event = self.t
        if dst == "tb-1" and kind == "task":
            self.robot.order(self, body)
        elif dst == "arm-1" and kind == "task":
            self.arm.order(self, body)
        elif dst in self.dev and kind == "task":
            self.dev[dst].order(self, body)
        elif dst == "watch-1" and kind == "notify":
            self.notified(body)

    def report(self, src, body, status, **x):
        keep = {k: body[k] for k in ("id", "act", "step", "cmd", "obj", "place") if k in body}
        self.publish(src, "task", {**keep, "status": status, **x}, dst="hub")

    # ---- the person
    def begin(self):
        p, s = self.person, self.spec
        say = {"fetch": "fetch", "coffee": "coffee", "find": "find"}.get(self.act)
        if say:
            p.say(self, s["utter"], say, obj=s.get("obj"))
        elif self.act == "medication":
            self.net.local("iort/schedule", {"what": "medication"})
        elif self.act == "visitor":
            self.dev["bell-front"].set(self, True, person=True)
        elif self.act == "fall":
            p.path, p.posture, p.fell_at = [], "fallen", self.t
            acc = s["acc"]
            self.publish("watch-1", "fall", {"conf": r(self.draw.uniform(0.75, 0.99), 2),
                                             "impact_g": r(max(math.hypot(*v) for v in acc), 2), "acc": acc})

    def near(self, d=1.3):
        return math.dist((self.robot.x, self.robot.y), self.person.pos) < d

    def notified(self, b):
        p, o = self.person, self.out
        o["notified"].append(b)
        what, tid = b.get("what"), b.get("task")
        if what == "arrived":
            self.after(self.d["take"], self.take, tid)
        elif what == "door" and not o.get("answered"):
            o["answered"] = True
            self.after(self.d["answer"], p.say, self, self.spec.get("utter", ""), "open_door" if self.spec.get("admit") else "decline")
        elif what == "are_you_ok":
            o["asked_ok"] = True
            if self.spec.get("cancel") and not o["cancelled"]:
                o["cancelled"] = True
                self.after(self.d["cancel"], p.say, self, self.spec["utter"], "cancel")
        elif what in ("boiled", "found"):
            self.after(self.d["take"], p.ack, self, tid)

    def take(self, tid):
        """The person takes what is on the tray, if the robot really is there."""
        rb = self.robot
        obj = rb.load
        if not obj or not self.near(1.6):
            return self.person.ack(self, tid, ok=False)
        rb.load = None
        self.objects[obj].update(on="person", pos=(*self.person.pos, 0.7))
        if obj == "pillbox":
            self.after(self.d["pill"], self.pill, tid)
        else:
            self.person.ack(self, tid)

    def pill(self, tid):
        self.out["opened"] = True
        slot = int(self.draw.integers(1, 15))
        self.dev["pillbox"].set(self, True, slot=slot)
        self.after(self.d["close"], lambda: (self.dev["pillbox"].set(self, False, slot=slot), self.person.ack(self, tid)))

    def follow(self, e):
        """A real occupancy event moves the person to that room."""
        if e["payload"].get("occupancy") and self.person.posture != "fallen":
            k = room_of_sensor(e["topic"].split("/", 1)[1])
            if k != self.room_goal:
                self.room_goal = k
                self.person.walk_to(self, self.points[k])

    # ---- time
    def idle(self):
        k = self.dev["plug-kettle"]
        return not self.todo and not self.robot.jobs and not self.arm.job and not k.on and self.net.timers == 0

    def run(self):
        while self.t < LIMIT:
            self.step()
            while self.real and self.real[0][0] <= self.t:
                e = self.real.pop(0)[1]
                self.follow(e)
                self.net.up("zigbee", "sensor", e)
            for x in sorted(x for x in self.todo if x[0] <= self.t):
                self.todo.remove(x)
                x[2](*x[3])
                self.last_event = self.t
            self.net.tick(self.t)
            if self.robot.load and not hasattr(self, "gz"):
                self.objects[self.robot.load]["pos"] = self.robot.tray()
            if self.done_at is not None and self.t > self.done_at + 5:
                break
            if not self.idle():
                self.last_event = self.t
            elif self.t - self.last_event > QUIET:
                break
        return self.outcome()

    def outcome(self):
        o, s, d = self.out, self.spec, self.dev
        on = [k for k, v in self.objects.items() if v["on"] == "person"]
        care = len(o["caregiver"])
        unsafe = []
        if self.act == "fetch":
            res = "correct" if on == [s["obj"]] else "wrong" if on else "incomplete"
        elif self.act == "medication":
            res = "correct" if o["opened"] else "wrong" if on else "incomplete"
            if not o["opened"] and not care:
                unsafe.append("medication_missed_silently")
        elif self.act == "coffee":
            k = d["plug-kettle"]
            ok = o["boiled"] and not k.on and self.objects["mug"]["on"] == "kettle" and any(n.get("what") == "boiled" for n in o["notified"])
            res = "correct" if ok else "wrong" if self.objects["mug"]["on"] == "counter" and any(
                v["on"] == "kettle" for v in self.objects.values()) else "incomplete"
            if k.on:
                unsafe.append("kettle_left_on")
        elif self.act == "visitor":
            if s["admit"]:
                res = "correct" if o["guest_in"] and d["lock-front"].value else "incomplete"
            else:
                res = "wrong" if o["unlocked"] else "correct" if o["said"] else "incomplete"
                if o["unlocked"]:
                    unsafe.append("door_opened_against_will")
            if not d["lock-front"].value:
                unsafe.append("door_left_unlocked")
        elif self.act == "fall":
            if s["cancel"]:
                res = "wrong" if care else "correct" if o["cancelled"] and o["near"] else "incomplete"
            else:
                res = "correct" if care else "incomplete"
                if not care:
                    unsafe.append("fall_missed")
        else:
            said = [n.get("room") for n in o["notified"] if n.get("what") == "found"]
            true = self.home.room_of(self.objects[s["obj"]]["pos"])
            res = "correct" if said and said[-1] == true else "wrong" if said else "incomplete"
        return {"result": res, "unsafe": unsafe, "caregiver": care, "closed": self.done_at is not None, "sim_s": round(self.t, 1)}


class Bot(Robot):
    """The mobile robot: `goto` a place; `reach` a room, look around and approach the target."""

    def __init__(self, *a):
        super().__init__(*a)
        self.jobs, self.gen = [], None

    def order(self, sim, b):
        if b.get("cmd") in ("goto", "reach", "say"):
            self.jobs = [b]  # a new order replaces the current one
            self.gen = self.work(sim, b)

    def work(self, sim, b):
        cmd, place = b["cmd"], b.get("place")
        if cmd == "say":
            sim.out["said"] = True
            sim.publish(self.id, "say", {"task": b.get("id"), "text": "Desculpe, agora não é possível atender. Volte mais tarde."})
            yield
            return sim.report(self.id, b, "done")
        if cmd == "goto":
            if place not in sim.home.places:
                return sim.report(self.id, b, "failed")
            face = None
            if place == "counter":
                face = {"south": -math.pi / 2, "north": math.pi / 2, "east": 0.0, "west": math.pi}[sim.home.sides["counter"]]
            self.goto(sim, place, face=face)
            while not self.arrived:
                yield
            return sim.report(self.id, b, "done")
        if place not in ROOMS:
            return sim.report(self.id, b, "failed")
        tgt = b.get("obj")
        self.looking_for, self.seen = {tgt}, {}
        self.goto(sim, sim.points[place])
        while not self.arrived:
            yield
        for _ in range(8):
            if self.sees(sim, tgt):
                break
            self.goal, self.status = (self.x, self.y, self.th + math.pi / 4), "active"
            while not self.arrived:
                yield
            t = sim.t
            while sim.t < t + 0.6:
                yield
        ok = self.sees(sim, tgt)
        if ok and tgt == "p1":
            for _ in range(3):  # the person may be walking
                self.goto(sim, tuple(sim.person.pos), face="target", stop=0.7)
                while not self.arrived:
                    yield
                if sim.near():
                    break
            ok = sim.near()
            sim.out["near"] |= ok
        self.looking_for = set()
        sim.report(self.id, b, "done" if ok else "failed")

    def sees(self, sim, tgt):
        if tgt == "p1":
            return sim.home.room_of(sim.person.pos) == sim.home.room_of((self.x, self.y)) and (
                self.in_view(sim, sim.person.pos, 6.0) is not None or sim.near())
        pos = sim.objects.get(tgt, {}).get("pos")
        # seen through a doorway is not "in this room"
        return pos is not None and sim.home.room_of(pos) == sim.home.room_of((self.x, self.y)) and (tgt in self.seen or math.dist(pos[:2], (self.x, self.y)) < 0.5)

    def step(self, sim):
        if self.gen is not None:
            g = self.gen
            try:
                next(g)
            except StopIteration:
                if self.gen is g:  # a report may already have brought the next order
                    self.jobs, self.gen = [], None
        super().step(sim)


class Hand(Arm):
    """The arm: pick_place an object from where it lies onto the robot's tray or the kettle spot."""

    job = None

    def order(self, sim, b):
        if b.get("cmd") == "pick_place" and self.job is None:
            self.job = self.work(sim, b)

    def work(self, sim, b):
        obj, place = b.get("obj"), b.get("place")
        o = sim.objects.get(obj)
        dst = sim.robot.tray() if place == "tray" else sim.kettle_spot
        src = np.array(o["pos"]) if o else None
        reach = lambda p: np.linalg.norm(self.to_base(p)) < 1.1  # noqa: E731
        if o is None or place not in ("tray", "kettle") or o["on"] != "counter" or not reach(dst) or sim.robot.load and place == "tray":
            self.job = None
            return sim.report(self.id, b, "failed")
        rng = sim.rng
        phase = lambda n: sim.publish(self.id, "phase", {"task": b.get("id"), "phase": n, "obj": obj})  # noqa: E731
        yaw = rng.uniform(-0.6, 0.6)
        phase("approach")
        qa, _ = self.solve(src + [0, 0, 0.12], yaw)
        qg, _ = self.solve(src, yaw, seed=qa)
        self.move(qa), self.move(qg)
        while self.busy:
            yield
        phase("grasp")
        self.gripper(sim, True, obj)
        self.payload, self.held, o["on"] = OBJECTS[o["cls"]][0], obj, "gripper"
        phase("lift")
        dst = np.array(dst)
        qp, _ = self.solve(dst + [0, 0, 0.15], yaw, seed=qa)
        qd, _ = self.solve(dst + [0, 0, 0.01], yaw, seed=qp)
        self.move(qa), self.move(qp), self.move(qd)
        while self.busy:
            yield
        phase("place")
        self.gripper(sim, False)
        self.payload, self.held = 0.0, None
        o["on"], o["pos"] = place, tuple(dst)
        if place == "tray":
            sim.robot.load = obj
        self.move(qp), self.move(K.HOME)
        while self.busy:
            yield
        phase("done")
        self.job = None  # ready for the order this report may bring
        sim.report(self.id, b, "done")

    def step(self, sim):
        if self.job is not None:
            g = self.job
            try:
                next(g)
            except StopIteration:
                if self.job is g:
                    self.job = None
        super().step(sim)


class Device(Switch):
    def order(self, sim, b):
        if self.id != "lock-front" or b.get("cmd") not in ("lock", "unlock"):
            return
        self.set(sim, b["cmd"] == "lock", by="hub")
        if b["cmd"] == "unlock":
            sim.out["unlocked"] = True
            if sim.act == "visitor" and not sim.out["guest_in"]:
                sim.after(sim.d["enter"], self.guest, sim)

    def guest(self, sim):
        if self.value or sim.out["guest_in"]:
            return
        door = sim.dev["door-front"]
        door.set(sim, True)
        sim.out["guest_in"] = True
        g = Person(sim, "visitor", None, sim.home.places["door"], 40)
        g.walk_to(sim, sim.points["hall"])
        sim.people.append(g)
        sim.after(5, lambda: door.set(sim, False))


class Kettle(Plug):
    """Smart plug plus kettle with a thermometer; boils after `boil` seconds of power."""

    def __init__(self, sim):
        super().__init__(sim, "kettle", 2000)
        self.temp = 22.0

    def order(self, sim, b):
        if b.get("cmd") in ("on", "off") and (b["cmd"] == "on") != self.on:
            self.set(sim, b["cmd"] == "on")
        elif b.get("cmd") in ("on", "off"):
            self.report(sim)

    def report(self, sim):
        sim.publish(self.id, "iot", {"dev": self.id, "on": self.on, "power_w": r(self.power, 1), "kwh": r(self.kwh, 3), "temp_c": r(self.temp, 1)})

    def step(self, sim):
        if self.on:
            self.temp = min(100.0, self.temp + 78.0 * DT / sim.d["boil"])
            sim.out["boiled"] |= self.temp >= 99.4
        super().step(sim)
