"""IoRT shared-activity experiment (phase C1): people with a wearable, a mobile robot, a
manipulator arm, cameras and the CASAS home sensors, coordinated by the real Home Assistant.

One process plays the radio side of the home. Every wireless hop goes through the chosen
communication system (sembench profile: conventional baseline, v1 or v2) and a sembench
channel; Home Assistant only sees what the receiver accepted, and agents only see what
their receiver accepted:

  sensors  --(Zigbee-like link)-->  HA            real CASAS events, replayed in order
  wearable --(BLE-like link)----->  HA            requests, generated from real activity labels
  robot/arm/camera --(Wi-Fi)----->  HA            status reports
  HA --(same links, downlink)---->  robot/arm/camera/wearable   commands and notifications

Shared activity (fetch and deliver), orchestrated by HA automations:
  1. the person asks on the watch for an object, to be brought to the room they are in
  2. HA sends the robot to the pickup point; the robot reports its route room by room
  3. at the pickup point HA asks the arm to pick the object; the arm reports the grasp
  4. HA sends the robot to the requested room; on arrival HA asks that room's camera
  5. the camera reports whether a person is there (from the real presence sensors)
  6. person present -> HA tells the robot to hand over; robot confirms; HA notifies the watch

Each task is scored, not timed: completed correctly (watch notified, right object, right
room), completed wrongly (a corrupted message changed object/room/task), or not completed.
There are no retries: a lost command stalls the task, exactly as a single-attempt protocol.

Requests are triggered by the real CASAS activity labels (begin of Cook_*, Eat_*, Relax,
Watch_TV, Read, Work_*; at most one request per activity type per simulated hour); the request itself is a scenario assumption, the timing and the
person's room come from the data.
"""

import argparse
import copy
import gzip
import json
import queue
import random
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import paho.mqtt.client as mqtt
import requests
import websocket

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[1]
HA = "http://127.0.0.1:8123"

from layout import ADJ, LINKS, PICKUP, ROOMS, SENSOR_ROOM, TRIGGERS, route  # noqa: E402,F401


def same_meaning(a, b, rel=1e-4):
    """Equal up to numeric rounding (|x - y| <= rel * max(1, |x|)); ints equal floats of
    the same value. Used to separate harmless quantization from wrong content."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_meaning(a[k], b[k], rel) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same_meaning(x, y, rel) for x, y in zip(a, b))
    num = (int, float)
    if isinstance(a, num) and isinstance(b, num) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(a - b) <= rel * max(1.0, abs(a))
    return a == b


# ----------------------------------------------------------------- radio side
class Radio:
    """One communication system (sembench profile) over per-link sembench channels."""

    def __init__(self, cfg, profile_ids, channels, train, campaign_seed):
        from sembench.channel import Channel
        from sembench.core import TxBlock, resolve, seed
        from sembench.data import PayloadView, read_manifest

        self.TxBlock, self.Channel = TxBlock, Channel
        self.ends = {}
        self.stats = {}
        cache = ROOT / "runs" / "states"
        cache.mkdir(parents=True, exist_ok=True)
        for link, pid in profile_ids.items():
            if pid is None:
                self.ends[link] = None
                continue
            prof = next(p for p in cfg["profiles"] if p["id"] == pid)
            settings = copy.deepcopy(prof.get("settings", {}))
            settings["contract"] = cfg["contracts"]["structured"]
            fac = resolve(prof["factory"])()
            path = cache / f"iort-{Path(train).stem}--{pid}.bin"
            if path.exists():
                state = path.read_bytes()
                snd = fac.sender_from_state(state, settings, "structured")
            else:
                ts = seed(cfg["campaign"], "training", pid, "structured") % 2**32
                random.seed(ts)
                np.random.seed(ts)
                rows = read_manifest(train, ("structured",), load=False, verify=False)
                snd, state = fac.fit(PayloadView(rows, Path(train).parent), settings, "structured")
                path.write_bytes(state)
            rcv = fac.restore(bytes(state), copy.deepcopy(settings), "structured")
            ch = next(c for c in cfg["channels"] if c["id"] == channels[link])
            rng = np.random.default_rng(seed(campaign_seed, link, pid, channels[link]) % 2**63)
            self.ends[link] = (snd, rcv, Channel(ch, rng))
            self.stats[link] = {"profile": pid, "channel": channels[link], "sent": 0, "accepted": 0,
                                "exact": 0, "silent": 0, "silent_wrong": 0, "uses": 0,
                                "state_bytes": len(state)}

    def send(self, link, value):
        """-> (accepted, delivered value)."""
        end = self.ends[link]
        if end is None:  # reference run: ideal link
            return True, copy.deepcopy(value)
        snd, rcv, ch = end
        st = self.stats[link]
        blocks = snd.encode(copy.deepcopy(value))
        obs = []
        for b in blocks:
            b = b if isinstance(b, self.TxBlock) else self.TxBlock(np.asarray(b))
            o, cost = ch.transmit(b)
            st["uses"] += cost["uses"]
            if o is not None:
                obs.append(o)
        try:
            d = rcv.decode(obs)
            acc, val = bool(d.accepted), d.value
        except Exception:
            acc, val = False, None
        st["sent"] += 1
        st["accepted"] += acc
        st["exact"] += acc and val == value
        st["silent"] += acc and val != value
        st["silent_wrong"] += acc and val != value and not same_meaning(value, val)
        return acc, (val if acc else None)


# ----------------------------------------------------------------- agents
class Agents:
    def __init__(self, sim):
        self.sim = sim
        self.robot = {"room": "living_room", "battery": 100, "carrying": None, "task": None}

    def pose(self, room):
        x, y = ROOMS[room]
        return round(x, 2), round(y, 2)

    def robot_report(self, state, task_id, extra=None):
        x, y = self.pose(self.robot["room"])
        msg = {"robot": "tb1", "state": state, "room": self.robot["room"], "x": x, "y": y,
               "battery": self.robot["battery"], "task_id": task_id, "ts": self.sim.now()}
        if extra:
            msg.update(extra)
        self.sim.uplink("robot", "iort/up/robot/tb1", msg)

    def drive(self, to, task_id):
        for r in route(self.robot["room"], to)[1:]:
            self.robot["room"] = r
            self.robot["battery"] = max(5, self.robot["battery"] - 1)
            self.robot_report("navigating", task_id)

    def on_command(self, dest, cmd):
        """A command the agent's receiver accepted."""
        if not isinstance(cmd, dict):
            return
        tid = cmd.get("task_id")
        c = cmd.get("cmd")
        if dest == "tb1":
            if c == "fetch":
                pickup = cmd.get("pickup")
                if pickup not in ROOMS:
                    return self.robot_report("error", tid, {"reason": "bad_room"})
                self.drive(pickup, tid)
                self.robot_report("at_pickup", tid, {"object": cmd.get("object")})
            elif c == "deliver":
                room = cmd.get("room")
                if room not in ROOMS:
                    return self.robot_report("error", tid, {"reason": "bad_room"})
                self.drive(room, tid)
                self.robot_report("arrived", tid, {"object": self.robot["carrying"]})
            elif c == "handover":
                obj = self.robot["carrying"]
                self.robot["carrying"] = None
                self.robot_report("handed_over", tid, {"object": obj})
            elif c == "abort":
                self.robot["carrying"] = None
                self.robot_report("idle", tid)
        elif dest == "arm1" and c == "pick":
            obj = cmd.get("object")
            if self.robot["room"] == "kitchen" or self.robot["room"] == PICKUP.get(obj):
                self.robot["carrying"] = obj
                self.sim.uplink("arm", "iort/up/arm/arm1", {"arm": "arm1", "state": "grasped",
                                "object": obj, "gripper": 0.42, "task_id": tid, "ts": self.sim.now()})
            else:
                self.sim.uplink("arm", "iort/up/arm/arm1", {"arm": "arm1", "state": "failed",
                                "object": obj, "gripper": 0.0, "task_id": tid, "ts": self.sim.now()})
        elif dest.startswith("cam_") and c == "check_person":
            room = dest[4:]
            present = self.sim.presence(room)
            self.sim.uplink("camera", f"iort/up/camera/{dest}", {
                "camera": dest, "room": room, "person": present,
                "confidence": 0.91 if present else 0.07, "task_id": tid, "ts": self.sim.now()})
        elif dest == "watch_a" and cmd.get("notify") == "done":
            self.sim.watch_done(cmd)


class GazeboAgents:
    """Phase C2: commands go to the ROS 2 / Gazebo agents (c2/agent_node.py) over MQTT; their
    status reports come back and are sent over the agents' radio uplinks."""

    def __init__(self, sim):
        self.sim = sim
        self.seq = 0
        self.room_sent = None

    def person(self, room):
        self.room_sent = room  # placed in Gazebo at the next request (sync)

    def sync(self, ts):
        """Before a request: put the person model in the room the data says, and wait for the
        placement of exactly this request (nonce) to be confirmed."""
        self.sim.c.publish("c2/clock", json.dumps({"ts": ts}), qos=1)
        self.nonce = getattr(self, "nonce", 0) + 1
        self.sim.c.publish("c2/person", json.dumps({"room": self.room_sent or "living_room",
                                                     "nonce": self.nonce}), qos=1)
        end = time.time() + 30
        while time.time() < end:
            try:
                t, b = self.sim.c2q.get(timeout=0.5)
            except queue.Empty:
                continue
            if t == "c2/person_ack" and json.loads(b).get("nonce") == self.nonce:
                return
        self.sim.stats_gz_timeouts += 1

    def on_command(self, dest, cmd):
        if not isinstance(cmd, dict):
            return
        if dest == "watch_a":
            if cmd.get("notify") == "done":
                self.sim.watch_done(cmd)
            return
        if dest not in ("tb1", "arm1") and not dest.startswith("cam_"):
            return
        self.seq += 1
        seq = self.seq
        self.sim.c.publish(f"c2/cmd/{dest}", json.dumps({"payload": cmd, "seq": seq}), qos=1)
        end = time.time() + self.sim.a.gazebo_timeout
        while time.time() < end:
            try:
                t, b = self.sim.c2q.get(timeout=0.5)
            except queue.Empty:
                continue
            body = json.loads(b)
            if t.startswith("c2/up/"):
                _, _, kind, ident = t.split("/", 3)
                self.sim.uplink(kind, f"iort/up/{kind}/{ident}", body, settle=False)
            elif t == "c2/done" and body.get("seq") == seq:
                return
        self.sim.stats_gz_timeouts += 1


# ----------------------------------------------------------------- simulation
class Sim:
    def __init__(self, a, radio, tok):
        self.a, self.radio, self.tok = a, radio, tok
        self.h = {"Authorization": "Bearer " + tok}
        self.clock = None
        self.occ = {}
        self.tasks = {}
        self.last_req = {}
        self.last_on_room = None
        self.downq = queue.Queue()
        self.last_ha = time.time()
        self.lock = threading.Lock()
        self.c2q = queue.Queue()
        self.stats_gz_timeouts = 0
        self.agents = GazeboAgents(self) if a.agents == "gazebo" else Agents(self)
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="iort-sim")
        self.c.on_message = self.on_message
        self.c.connect("127.0.0.1", 1883)
        self.c.subscribe("iort/down/#", qos=1)
        if a.agents == "gazebo":
            for t in ("c2/up/#", "c2/done", "c2/person_ack"):
                self.c.subscribe(t, qos=1)
        self.c.loop_start()
        self.ws = websocket.create_connection(HA.replace("http", "ws") + "/api/websocket", timeout=600)
        self.ws.recv()
        self.ws.send(json.dumps({"type": "auth", "access_token": tok}))
        self.ws.recv()
        self.ws.send(json.dumps({"id": 1, "type": "subscribe_events", "event_type": "state_changed"}))
        self.ws.recv()
        threading.Thread(target=self._ws_loop, daemon=True).start()
        self.ha_log = []

    def _ws_loop(self):
        while True:
            try:
                m = json.loads(self.ws.recv())
            except Exception:
                return
            if m.get("type") == "event":
                d = m["event"]["data"]
                with self.lock:
                    self.last_ha = time.time()
                    if d["entity_id"].startswith(("light.", "switch.", "input_boolean.", "counter.")):
                        self.ha_log.append({"entity": d["entity_id"], "state": (d.get("new_state") or {}).get("state"),
                                            "brightness": ((d.get("new_state") or {}).get("attributes") or {}).get("brightness")})

    def on_message(self, client, userdata, msg):
        if msg.topic.startswith("c2/"):
            self.c2q.put((msg.topic, msg.payload))
            return
        with self.lock:
            self.last_ha = time.time()
        self.downq.put((msg.topic, msg.payload))

    def now(self):
        return self.clock

    def presence(self, room):
        # CASAS motion sensors pulse ON then OFF within about a second, so "a person is in
        # the room" is modelled as: the most recent motion onset in the home was there.
        return self.last_on_room == room

    def person_room(self):
        return self.last_on_room or "living_room"

    def uplink(self, link, topic, msg, settle=True):
        ok, val = self.radio.send(link, {"topic": topic, "payload": msg})
        if ok and isinstance(val, dict) and isinstance(val.get("topic"), str):
            self.c.publish(val["topic"], json.dumps(val.get("payload")), qos=1)
        # Agent traffic can trigger a chain of HA commands: give HA time to react.
        if settle:
            self.settle(self.a.settle_ms if link == "sensor" else self.a.agent_settle_ms)

    def watch_done(self, note):
        t = self.tasks.get(note.get("task_id"))
        if t is None:
            self.tasks.setdefault("_spurious", 0)
            self.tasks["_spurious"] += 1
            return
        t["done"] = {"object": note.get("object"), "room": note.get("room")}

    def settle(self, ms=None):
        """Process downlink until HA and the radio are both idle."""
        settle = (ms or self.a.settle_ms) / 1000
        since = time.time()
        while True:
            try:
                topic, payload = self.downq.get(timeout=0.004)
            except queue.Empty:
                with self.lock:
                    idle = time.time() - max(self.last_ha, since)
                if idle >= settle and self.downq.empty():
                    return
                continue
            try:
                cmd = json.loads(payload)
            except Exception:
                continue
            dest = topic.rsplit("/", 1)[-1]
            link = "watch" if dest.startswith("watch") else ("camera" if dest.startswith("cam_") else
                                                              "arm" if dest.startswith("arm") else "robot")
            ok, val = self.radio.send(link, {"topic": topic, "payload": cmd})
            if ok and isinstance(val, dict):
                self.agents.on_command(str(val.get("topic", "")).rsplit("/", 1)[-1], val.get("payload"))

    def reset(self):
        call = lambda d, s, data: requests.post(f"{HA}/api/services/{d}/{s}", headers=self.h, json=data, timeout=60)
        for s in SENSOR_ROOM:
            self.c.publish(f"zigbee2mqtt/{s}", json.dumps({"occupancy": False}), qos=1)
        self.c.publish("zigbee2mqtt/main_door", json.dumps({"contact": True}), qos=1)
        for t in ("bathroom_a_temperature", "kitchen_temperature"):
            self.c.publish(f"zigbee2mqtt/{t}", json.dumps({"temperature": 20.0}), qos=1)
        time.sleep(3)
        call("light", "turn_off", {"entity_id": "all"})
        call("switch", "turn_off", {"entity_id": "all"})
        call("input_boolean", "turn_off", {"entity_id": "input_boolean.sleep_mode"})
        for cnt in ("counter.door_openings", "counter.fridge_openings", "counter.tasks_done"):
            call("counter", "reset", {"entity_id": cnt})
        time.sleep(4)
        with self.lock:
            self.ha_log.clear()
        while not self.downq.empty():
            self.downq.get()

    def run(self, events):
        tid = 0
        for e in events:
            self.clock = e["ts"]
            name = e["topic"].split("/", 1)[1]
            p = e["payload"]
            if "occupancy" in p:
                self.occ[name] = p["occupancy"]
                if p["occupancy"] and name in SENSOR_ROOM:
                    self.last_on_room = SENSOR_ROOM[name]
                    if isinstance(self.agents, GazeboAgents):
                        self.agents.person(self.last_on_room)
            self.uplink("sensor", e["topic"], p)
            lab = e.get("activity") or ""
            if lab.endswith('="begin"'):
                act = lab.split("=")[0]
                obj = next((o for k, o in TRIGGERS.items() if act.startswith(k)), None)
                ts = datetime.fromisoformat(e["ts"].replace("Z", ""))
                # One request per activity type per hour: CASAS repeats "begin" within one
                # occurrence of an activity.
                if obj and (act not in self.last_req or ts - self.last_req[act] >= timedelta(minutes=60)):
                    self.last_req[act] = ts
                    tid += 1
                    room = self.person_room()
                    if isinstance(self.agents, GazeboAgents):
                        self.agents.sync(e["ts"])
                    self.tasks[tid] = {"object": obj, "room": room, "activity": act, "ts": e["ts"], "done": None}
                    self.uplink("watch", "iort/up/watch/watch_a", {
                        "device": "watch_a", "event": "request", "task": "bring", "object": obj,
                        "to": room, "task_id": tid, "ts": e["ts"]})
        self.settle()

    def score(self):
        res = {"tasks": 0, "correct": 0, "wrong": 0, "not_completed": 0,
               "spurious_notifications": self.tasks.get("_spurious", 0)}
        for k, t in self.tasks.items():
            if k == "_spurious":
                continue
            res["tasks"] += 1
            d = t["done"]
            if d is None:
                res["not_completed"] += 1
            elif d["object"] == t["object"] and d["room"] == t["room"]:
                res["correct"] += 1
            else:
                res["wrong"] += 1
        return res


def load_events(home, days):
    out = []
    with gzip.open(ROOT / "data" / "z2m" / "events" / f"{home}.jsonl.gz", "rt") as f:
        for line in f:
            e = json.loads(line)
            if e["ts"][:10] in days:
                out.append(e)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", help="sembench config holding the profiles (omit for the reference run)")
    ap.add_argument("--profiles", default="{}", help='JSON {link: profile_id}; links: ' + ",".join(LINKS))
    ap.add_argument("--channels", default="{}", help="JSON {link: channel_id}")
    ap.add_argument("--train", default=str(ROOT / "data" / "iort" / "train.jsonl"))
    ap.add_argument("--home", default="rw110")
    ap.add_argument("--days", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--settle-ms", type=float, default=25.0)
    ap.add_argument("--agent-settle-ms", type=float, default=300.0)
    ap.add_argument("--agents", choices=["sim", "gazebo"], default="sim",
                    help="sim: kinematic agents in this process (C1); gazebo: ROS 2/Gazebo agents (C2)")
    ap.add_argument("--gazebo-timeout", type=float, default=240.0)
    ap.add_argument("--log-messages", help="write every uplink/downlink message (clean runs: training corpus)")
    a = ap.parse_args()
    tok = json.loads((ROOT / "stack" / ".secrets").read_text())["long_lived_token"]
    profiles = json.loads(a.profiles)
    channels = json.loads(a.channels)
    if a.config:
        cfg = json.loads(Path(a.config).read_text())
        radio = Radio(cfg, {k: profiles.get(k) for k in LINKS}, channels, a.train, a.output)
    else:
        radio = Radio({}, {k: None for k in LINKS}, {}, a.train, a.output)
    if a.log_messages:
        logf = open(a.log_messages, "w")
        orig = radio.send

        def logged(link, value):
            logf.write(json.dumps({"link": link, "value": value}, separators=(",", ":")) + "\n")
            return orig(link, value)
        radio.send = logged
    sim = Sim(a, radio, tok)
    sim.reset()
    t0 = time.time()
    events = load_events(a.home, set(a.days.split(",")))
    sim.run(events)
    res = {"days": a.days, "agents": a.agents, "gazebo_timeouts": sim.stats_gz_timeouts,
           "events": len(events), "seconds": round(time.time() - t0, 1),
           "score": sim.score(), "links": radio.stats, "tasks": {k: v for k, v in sim.tasks.items() if k != "_spurious"},
           "changes": sim.ha_log}
    Path(a.output).parent.mkdir(parents=True, exist_ok=True)
    Path(a.output).write_text(json.dumps(res, default=str))
    print(json.dumps({k: res[k] for k in ("days", "events", "seconds", "score", "links")}))


if __name__ == "__main__":
    main()
