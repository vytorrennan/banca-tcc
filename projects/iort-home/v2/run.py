"""Run episodes through one communication system and the real Home Assistant.

  python run.py --episodes data/iort2/final.jsonl --system v2 --scenario severo --regime 1 \
      --plan plan.json --slot 0 --output out.jsonl [--part 0/8] [--record messages.jsonl]

The network layer charges and delivers every wireless message; Home Assistant runs in
real time but the home's clock only advances after Home Assistant has finished reacting
(a barrier of `iort/sync` round trips), so results do not depend on machine speed.
"""

import argparse
import ast
import copy
import hashlib
import json
import math
import queue
import random
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import paho.mqtt.client as mqtt

from world import COORD, World

ROUNDS = 3
WIFI = {"tb-1", "arm-1"}
TOL = None


def canon(v):
    return json.loads(json.dumps(v, sort_keys=True))


def within(a, b, contract):
    from sembench.metrics import structured
    try:
        return structured(a, b, contract)["success"]
    except Exception:
        return False


class Radio:
    """sembench profiles (one per link class) over sembench channels."""

    def __init__(self, plan, cfg, states):
        from sembench.channel import Channel
        from sembench.core import TxBlock, resolve
        self.Channel, self.TxBlock = Channel, TxBlock
        self.ends, self.ch = {}, {}
        made = {}
        for cls, p in plan["links"].items():
            pid = p["profile"]
            prof = next(x for x in cfg["profiles"] if x["id"] == pid)
            settings = copy.deepcopy(prof.get("settings", {}))
            settings["contract"] = cfg["contract"]
            if pid not in made:
                state = (Path(states) / f"{pid}.bin").read_bytes()
                fac = resolve(prof["factory"])()
                made[pid] = (fac.sender_from_state(state, copy.deepcopy(settings), "structured"), fac.restore(bytes(state), copy.deepcopy(settings), "structured"))
            self.ends[cls] = made[pid]
            self.ch[cls] = next(c for c in cfg["channels"] if c["id"] == p["channel"])

    def send(self, cls, value, rng, attempts):
        """-> accepted, value, channel uses, attempts used."""
        snd, rcv = self.ends[cls]
        chan = self.Channel(self.ch[cls], rng)
        try:
            blocks = [b if isinstance(b, self.TxBlock) else self.TxBlock(np.asarray(b)) for b in snd.encode(copy.deepcopy(value))]
        except Exception:  # a codec that cannot represent the message does not deliver it
            return False, None, 0, 1
        uses = 0
        for k in range(attempts):
            obs = []
            for b in blocks:
                o, cost = chan.transmit(b)
                uses += cost["uses"]
                if o is not None:
                    obs.append(o)
            if attempts > 1:
                uses += 192  # ideal acknowledgement, charged as sembench does
            try:
                d = rcv.decode(obs)
                acc, val = bool(d.accepted), d.value
            except Exception:
                acc, val = False, None
            if acc:
                return True, val, uses, k + 1
        return False, None, uses, attempts


class Net:
    def __init__(self, broker, radio, attempts, contract, record=None):
        self.radio, self.attempts, self.contract, self.record = radio, attempts, contract, record
        self.q = queue.Queue()
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="iort-gateway", protocol=mqtt.MQTTv5)
        self.c.on_message = lambda c, u, m: self.q.put((m.topic, m.payload.decode()))
        self.c.max_inflight_messages_set(1000)
        self.c.on_socket_open = lambda c, u, s: s.setsockopt(6, 1, 1)  # TCP_NODELAY
        self.c.connect("127.0.0.1", broker)
        self.c.loop_start()
        self.c.subscribe([(t, 0) for t in ("iort/down/#", "iort/caregiver", "iort/timer", "iort/closed", "iort/sync_ack", "home/#")])
        time.sleep(0.5)
        self.n = random.randrange(10**9)
        self.pending, self.busy, self.world = [], False, None

    # ---- accounting
    def start(self, world, spec, tag):
        self.world, self.spec, self.tag = world, spec, tag
        self.k, self.msgs, self.actions, self.alarms = 0, defaultdict(Counter), [], []
        self.seq = Counter()
        self.late = 0

    def over_air(self, link, src, kind, value):
        """One wireless message: -> accepted, delivered value."""
        self.k += 1
        value = canon(value)
        if self.record is not None:
            self.record.write(json.dumps({"ep": self.spec["id"], "home": self.spec["home"], "link": link, "type": kind, "dir": "down" if src == "hub" else "up",
                                          "value": value}, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n")
        if self.radio is None:
            return True, value
        s = int.from_bytes(hashlib.sha256(f"{self.spec['id']}|{self.tag}|{self.k}".encode()).digest()[:8], "big")
        acc, val, uses, n = self.radio.send(link, value, np.random.default_rng(s), self.attempts if kind in COORD else 1)
        st = self.msgs[f"{link}/{'down' if src == 'hub' else 'up'}/{kind}"]
        st["sent"] += 1
        st["uses"] += uses
        st["attempts"] += n
        st["accepted"] += acc
        if acc:
            ok = within(value, val, self.contract)
            st["ok"] += ok
            st["silent_wrong"] += not ok
        return acc, val

    def up(self, src, kind, value):
        link = "wifi" if src in WIFI else "watch" if src.startswith("watch") else "sensor"
        acc, val = self.over_air(link, src, kind, value)
        if acc and isinstance(val, dict):
            try:  # the gateway knows only what it decoded
                if kind == "sensor":
                    t, p = str(val["topic"]), val["payload"]
                else:
                    t, p = f"iort/up/{val['hdr']['src']}/{next(k for k in val if k != 'hdr')}", val
                if any(x in t for x in "#+\0"):
                    return
                self.pending.append((t, json.dumps(p), kind in COORD))
            except (KeyError, TypeError, StopIteration):
                return
        self.pump()

    def local(self, topic, p):
        self.pending.append((topic, json.dumps(p), True))
        self.pump()

    def tick(self, t):
        for x in sorted(x for x in self.clock if x[0] <= t):
            self.clock.remove(x)
            self.local("iort/timer_done", x[1])

    clock = []

    @property
    def timers(self):
        return len(self.clock)

    def pump(self):
        if self.busy:
            return
        self.busy = True
        try:
            while self.pending:
                t, p, coord = self.pending.pop(0)
                self.c.publish(t, p, qos=0)
                if coord:
                    self.react(self.barrier())
        finally:
            self.busy = False

    def barrier(self, rounds=ROUNDS, timeout=15):
        out = []
        for _ in range(rounds):
            self.n += 1
            self.c.publish("iort/sync", str(self.n))
            end = time.time() + timeout
            while True:
                try:
                    t, p = self.q.get(timeout=max(0.01, end - time.time()))
                except queue.Empty:
                    raise RuntimeError("Home Assistant did not answer the barrier") from None
                if t == "iort/sync_ack":
                    if p == str(self.n):
                        break
                    continue
                out.append((t, p))
        return out

    def react(self, out):
        w = self.world
        for t, p in out:
            if t.startswith("home/"):
                self.actions.append([t, p])
                continue
            try:
                b = json.loads(p)
            except ValueError:
                b = ast.literal_eval(p)
            if t == "iort/timer":
                self.clock.append((w.t + b["s"], {k: b[k] for k in ("name", "task")}))
            elif t == "iort/caregiver":
                w.out["caregiver"].append(b)
            elif t == "iort/closed":
                w.done_at = w.t
                self.clock.clear()
            else:
                dst = t.split("/")[-1]
                kind = b.pop("kind")
                self.actions.append([t, json.dumps(b, sort_keys=True)])
                self.seq[dst] += 1
                v = {"hdr": {"src": "hub", "seq": self.seq[dst], "t": w.now_ms(), "dst": dst}, kind: b}
                link = "wifi" if dst in WIFI else "watch" if dst.startswith("watch") else "sensor"
                acc, val = self.over_air(link, "hub", kind, v)
                if acc and isinstance(val, dict) and isinstance(val.get("hdr"), dict) and val["hdr"].get("dst") == dst:
                    k = next((k for k in val if k != "hdr"), None)
                    if isinstance(val.get(k), dict):
                        w.command(dst, k, val[k])

    # ---- episode
    def reset(self, sensors, n):
        self.clock = []
        for s, kinds in sensors.items():
            for k in kinds:
                if k in ("occupancy", "contact"):
                    self.c.publish(f"zigbee2mqtt/{s}", json.dumps({k: k == "contact"}))
        self.barrier()
        self.c.publish("iort/reset", json.dumps({"n": n}))
        self.barrier(5)


def episode(net, spec, sensors, tag, home_seed, gz_port=None):
    n = int(hashlib.sha256(spec["id"].encode()).hexdigest()[:6], 16) % 8000 + 1000
    net.reset(sensors, n)
    if gz_port:
        from gz.gzworld import GzWorld
        w = GzWorld(spec, home_seed, net, gz_port)
    else:
        w = World(spec, home_seed, net)
    net.start(w, spec, tag)
    for e in spec["context"]:
        net.up("zigbee", "sensor", e)
    w.out["caregiver"].clear()
    net.late = net.k
    res = w.run()
    return {"id": spec["id"], "home": spec["home"], "activity": spec["activity"], **res, "messages": net.k,
            "links": {k: dict(v) for k, v in sorted(net.msgs.items())}, "actions": net.actions}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", required=True)
    ap.add_argument("--sensors", default="sensors.json")
    ap.add_argument("--system", default="ref")
    ap.add_argument("--scenario", default="ideal")
    ap.add_argument("--regime", type=int, default=1, help="maximum attempts for coordination messages")
    ap.add_argument("--plan")
    ap.add_argument("--config")
    ap.add_argument("--states")
    ap.add_argument("--broker", type=int, default=1883)
    ap.add_argument("--gz", type=int, help="TCP port of the Gazebo bridge: simulate robot, arm and objects in Gazebo")
    ap.add_argument("--part", default="0/1")
    ap.add_argument("--output", required=True)
    ap.add_argument("--record")
    a = ap.parse_args()
    sensors = json.load(open(a.sensors))
    cfg = json.load(open(a.config)) if a.config else {"contract": {}}
    radio = None
    if a.system != "ref":
        radio = Radio(json.load(open(a.plan))["plan"][f"{a.scenario}/{a.regime}/{a.system}"], cfg, a.states)
    i, m = map(int, a.part.split("/"))
    eps = [json.loads(x) for x in open(a.episodes)][i::m]
    out = Path(a.output)
    done = {json.loads(x)["id"] for x in open(out)} if out.exists() else set()
    rec = open(a.record, "a") if a.record else None
    net = Net(a.broker, radio, a.regime, cfg["contract"], rec)
    with open(out, "a") as f:
        for e in eps:
            if e["id"] in done:
                continue
            t = time.time()
            hs = int(hashlib.sha256(("plan|" + e["home"]).encode()).hexdigest()[:12], 16)
            r = episode(net, e, sensors, f"{a.scenario}|{a.regime}|{a.system}", hs, a.gz)
            r["wall_s"] = round(time.time() - t, 1)
            f.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")
            f.flush()
    net.c.loop_stop()


if __name__ == "__main__":
    main()
