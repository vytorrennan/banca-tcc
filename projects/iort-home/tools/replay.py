"""Gateway, online half: replay a delivered stream into the real Home Assistant and record
what the automations did.

1. Reset: every actuator off, counters reset, sleep mode off, every sensor published as
   clear/closed/20 C (through the clean path, before recording starts).
2. Publish, in order, each message the receiver accepted (topic and payload exactly as
   decoded; a wrong decode is delivered as wrong). After each message the replay waits
   until HA has produced no state change for --settle-ms, so every message is fully
   processed (state update and automations) before the next one: runs are reproducible.
3. Record every state change of lights, switches, the sleep-mode helper and the counters
   through HA's websocket API, until HA has been quiet for --quiet seconds.

`--source events` replays the original events with no codec/channel: the reference run.
"""

import argparse
import gzip
import json
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt
import requests
import websocket

ROOT = Path(__file__).resolve().parents[1]
HA = "http://127.0.0.1:8123"
WATCH = ("light.", "switch.", "input_boolean.", "counter.")


def token():
    return json.loads((ROOT / "stack" / ".secrets").read_text())["long_lived_token"]


def call(h, domain, service, data):
    r = requests.post(f"{HA}/api/services/{domain}/{service}", headers=h, json=data, timeout=60)
    r.raise_for_status()


def entities(h):
    return [s["entity_id"] for s in requests.get(HA + "/api/states", headers=h, timeout=30).json()]


class Recorder(threading.Thread):
    def __init__(self, tok):
        super().__init__(daemon=True)
        self.ws = websocket.create_connection(HA.replace("http", "ws") + "/api/websocket", timeout=600)
        self.ws.recv()
        self.ws.send(json.dumps({"type": "auth", "access_token": tok}))
        assert json.loads(self.ws.recv())["type"] == "auth_ok"
        self.ws.send(json.dumps({"id": 1, "type": "subscribe_events", "event_type": "state_changed"}))
        self.ws.recv()
        self.log = []
        self.last = time.time()
        self.recording = False
        self.published = 0
        self.lock = threading.Lock()

    def run(self):
        while True:
            try:
                msg = json.loads(self.ws.recv())
            except Exception:
                return
            if msg.get("type") != "event":
                continue
            d = msg["event"]["data"]
            eid = d["entity_id"]
            ns = d.get("new_state") or {}
            with self.lock:
                self.last = time.time()
                if self.recording and eid.startswith(WATCH):
                    self.log.append({"after": self.published, "entity": eid, "state": ns.get("state"),
                                     "brightness": (ns.get("attributes") or {}).get("brightness")})


def load_stream(a):
    if a.source == "events":
        days = set(a.days.split(","))
        out = []
        with gzip.open(ROOT / "data" / "z2m" / "events" / f"{a.home}.jsonl.gz", "rt") as f:
            for line in f:
                e = json.loads(line)
                if e["ts"][:10] in days:
                    out.append({"topic": e["topic"], "payload": e["payload"]})
        return out
    out = []
    for line in open(a.source):
        r = json.loads(line)
        out.append(r["value"] if r["accepted"] else None)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="'events' or a transmit.py output file")
    ap.add_argument("--home", default="rw110")
    ap.add_argument("--days", default="")
    ap.add_argument("--output", required=True)
    ap.add_argument("--rate", type=float, default=150.0, help="messages per second")
    ap.add_argument("--quiet", type=float, default=8.0)
    ap.add_argument("--settle-ms", type=float, default=25.0,
                    help="after each message, wait until HA has produced no state change for this long")
    ap.add_argument("--max-wait-ms", type=float, default=400.0)
    a = ap.parse_args()
    tok = token()
    h = {"Authorization": "Bearer " + tok}
    stream = load_stream(a)

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="iort-replay")
    c.connect("127.0.0.1", 1883)
    c.loop_start()
    rec = Recorder(tok)
    rec.start()

    # Reset.
    ents = entities(h)
    sensors = {e["topic"] for e in load_stream(argparse.Namespace(source="events", home=a.home,
                                                                    days=a.days))} if a.days else set()
    for e in ents:
        if e.startswith("binary_sensor.") or e.startswith("sensor.") and e.endswith("_temperature"):
            name = e.split(".", 1)[1].rsplit("_", 1)[0]
            sensors.add("zigbee2mqtt/" + name.replace("_temperature", "_temperature"))
    for t in sorted(sensors):
        name = t.split("/", 1)[1]
        if "temperature" in name:
            p = {"temperature": 20.0}
        elif name == "main_door":
            p = {"contact": True}
        else:
            p = {"occupancy": False}
        c.publish(t, json.dumps(p), qos=1).wait_for_publish()
    time.sleep(3)
    call(h, "light", "turn_off", {"entity_id": "all"})
    call(h, "switch", "turn_off", {"entity_id": "all"})
    call(h, "input_boolean", "turn_off", {"entity_id": "input_boolean.sleep_mode"})
    for cnt in ("counter.door_openings", "counter.fridge_openings"):
        call(h, "counter", "reset", {"entity_id": cnt})
    time.sleep(5)

    # Replay.
    with rec.lock:
        rec.recording = True
    t0 = time.time()
    gap = 1.0 / a.rate
    sent = dropped = 0
    for i, v in enumerate(stream):
        with rec.lock:
            rec.published = i
        if v is None:
            dropped += 1
            continue
        topic = v.get("topic") if isinstance(v, dict) else None
        payload = v.get("payload") if isinstance(v, dict) else None
        if not isinstance(topic, str) or not topic:
            dropped += 1
            continue
        try:
            c.publish(topic, json.dumps(payload), qos=1)
        except Exception:
            dropped += 1
            continue
        sent += 1
        target = t0 + sent * gap
        now = time.time()
        if target > now:
            time.sleep(target - now)
        # Serialize: let HA finish this message's state updates and automations first.
        start = time.time()
        settle = a.settle_ms / 1000
        while True:
            time.sleep(0.003)
            with rec.lock:
                idle = time.time() - max(rec.last, start)
            if idle >= settle or time.time() - start >= a.max_wait_ms / 1000:
                break
    with rec.lock:
        rec.published = len(stream)
    while time.time() - rec.last < a.quiet:
        time.sleep(1)
    with rec.lock:
        log = list(rec.log)
    c.loop_stop()
    c.disconnect()
    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"source": a.source, "messages": len(stream), "published": sent,
                               "not_delivered": dropped, "seconds": round(time.time() - t0, 1),
                               "changes": log}))
    print(json.dumps({"messages": len(stream), "published": sent, "not_delivered": dropped,
                      "changes": len(log), "seconds": round(time.time() - t0, 1)}))


if __name__ == "__main__":
    main()
