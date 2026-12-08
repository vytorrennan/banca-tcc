"""Configure the local Home Assistant for the replay experiment, entirely through its APIs.

1. Onboarding (owner user, core config, analytics off) - only on a fresh instance.
2. MQTT integration pointing at the local Mosquitto broker (config flow API).
3. MQTT discovery for every device of the replayed CASAS home, exactly as Zigbee2MQTT
   announces them (state topic zigbee2mqtt/<name>, JSON value templates), plus the
   actuators the automations drive (MQTT lights/switches in optimistic mode and helpers).

The access token and password are stored in stack/.secrets (git-ignored).
"""

import argparse
import gzip
import json
import secrets
import time
from pathlib import Path

import paho.mqtt.client as mqtt
import requests

ROOT = Path(__file__).resolve().parents[1]
SECRETS = ROOT / "stack" / ".secrets"
HA = "http://127.0.0.1:8123"
CLIENT_ID = HA + "/"

# Rooms whose lights follow motion, and the CASAS sensors that represent presence there.
ROOMS = {
    "kitchen": ["kitchen_area", "kitchen_stove", "kitchen_sink", "kitchen_refrigerator"],
    "dining_room": ["dining_room_area", "kitchen_dining_chair"],
    "living_room": ["living_room_area", "living_room_chair"],
    "bedroom": ["bedroom_a_area", "bedroom_a_door"],
    "bathroom_a": ["bathroom_a_area"],
    "bathroom_b": ["bathroom_b_area"],
    "office_a": ["office_a_area"],
    "office_b": ["office_b_area"],
    "hallway": ["hallway_a", "hallway_b"],
    "entryway": ["main_entryway", "entryway_b", "entryway_c"],
}
SWITCHES = ["exhaust_fan", "heater_bathroom", "heater_kitchen", "siren", "door_log"]


def save_secrets(d):
    SECRETS.write_text(json.dumps(d, indent=1))
    SECRETS.chmod(0o600)


def onboard():
    steps = requests.get(HA + "/api/onboarding", timeout=10).json()
    if SECRETS.exists():
        sec = json.loads(SECRETS.read_text())
    else:
        sec = {"username": "tcc", "password": secrets.token_urlsafe(18)}
    if not next(s for s in steps if s["step"] == "user")["done"]:
        r = requests.post(HA + "/api/onboarding/users", json={
            "client_id": CLIENT_ID, "name": "TCC", "username": sec["username"],
            "password": sec["password"], "language": "pt-BR"}, timeout=30)
        r.raise_for_status()
        code = r.json()["auth_code"]
        tok = requests.post(HA + "/auth/token", data={
            "grant_type": "authorization_code", "code": code, "client_id": CLIENT_ID}, timeout=30).json()
        sec["refresh_token"] = tok["refresh_token"]
        h = {"Authorization": "Bearer " + tok["access_token"]}
        requests.post(HA + "/api/onboarding/core_config", headers=h, json={}, timeout=30).raise_for_status()
        requests.post(HA + "/api/onboarding/analytics", headers=h, json={}, timeout=30).raise_for_status()
        requests.post(HA + "/api/onboarding/integration", headers=h, json={
            "client_id": CLIENT_ID, "redirect_uri": HA + "/?auth_callback=1"}, timeout=30)
    tok = requests.post(HA + "/auth/token", data={
        "grant_type": "refresh_token", "refresh_token": sec["refresh_token"], "client_id": CLIENT_ID},
        timeout=30).json()
    h = {"Authorization": "Bearer " + tok["access_token"]}
    if "long_lived_token" not in sec:
        import websocket  # websocket-client
        ws = websocket.create_connection(HA.replace("http", "ws") + "/api/websocket", timeout=30)
        ws.recv()
        ws.send(json.dumps({"type": "auth", "access_token": tok["access_token"]}))
        ws.recv()
        ws.send(json.dumps({"id": 1, "type": "auth/long_lived_access_token",
                            "client_name": "iort-replay", "lifespan": 3650}))
        sec["long_lived_token"] = json.loads(ws.recv())["result"]
        ws.close()
    save_secrets(sec)
    return {"Authorization": "Bearer " + sec["long_lived_token"]}


def ensure_mqtt(h):
    entries = requests.get(HA + "/api/config/config_entries/entry", headers=h, timeout=30).json()
    if any(e["domain"] == "mqtt" for e in entries):
        return
    f = requests.post(HA + "/api/config/config_entries/flow", headers=h,
                      json={"handler": "mqtt", "show_advanced_options": False}, timeout=30).json()
    # Newer versions open with a menu; pick the manual broker step if offered.
    if f.get("type") == "menu":
        f = requests.post(HA + f"/api/config/config_entries/flow/{f['flow_id']}", headers=h,
                          json={"next_step_id": "broker"}, timeout=30).json()
    r = requests.post(HA + f"/api/config/config_entries/flow/{f['flow_id']}", headers=h,
                      json={"broker": "127.0.0.1", "port": 1883, "protocol": "5",
                            "other_settings": {"set_client_cert": False, "set_ca_cert": "off",
                                               "transport": "tcp"}}, timeout=30).json()
    if r.get("type") != "create_entry":
        raise SystemExit(f"MQTT config flow did not finish: {r}")


def device_list(home):
    devs = {}
    with gzip.open(ROOT / "data" / "z2m" / "events" / f"{home}.jsonl.gz", "rt") as f:
        for line in f:
            e = json.loads(line)
            name = e["topic"].split("/", 1)[1]
            devs[name] = next(k for k in e["payload"] if k != "last_seen")
    return devs


def discovery(home):
    msgs = []
    for name, kind in sorted(device_list(home).items()):
        dev = {"identifiers": [f"casas_{home}_{name}"], "name": name, "manufacturer": "CASAS replay",
               "model": kind, "via_device": "zigbee2mqtt_bridge"}
        base = {"state_topic": f"zigbee2mqtt/{name}", "device": dev, "object_id": name}
        if kind == "occupancy":
            msgs.append((f"homeassistant/binary_sensor/{name}/occupancy/config", dict(
                base, name="Occupancy", unique_id=f"{name}_occupancy", device_class="occupancy",
                value_template="{{ value_json.occupancy }}", payload_on=True, payload_off=False)))
        elif kind == "contact":
            # Zigbee2MQTT exposes contact=true as closed; HA door: on = open.
            msgs.append((f"homeassistant/binary_sensor/{name}/contact/config", dict(
                base, name="Door", unique_id=f"{name}_contact", device_class="door",
                value_template="{{ value_json.contact }}", payload_on=False, payload_off=True)))
        elif kind == "temperature":
            msgs.append((f"homeassistant/sensor/{name}/temperature/config", dict(
                base, name="Temperature", unique_id=f"{name}_temperature", device_class="temperature",
                unit_of_measurement="°C", state_class="measurement",
                value_template="{{ value_json.temperature }}")))
    act = {"identifiers": ["iort_actuators"], "name": "Atuadores da casa", "manufacturer": "TCC"}
    for room in ROOMS:
        msgs.append((f"homeassistant/light/{room}/config", {
            "name": f"Luz {room}", "unique_id": f"light_{room}", "object_id": f"light_{room}",
            "command_topic": f"home/light/{room}/set", "schema": "json", "brightness": True,
            "optimistic": True, "device": act}))
    for sw in SWITCHES:
        msgs.append((f"homeassistant/switch/{sw}/config", {
            "name": sw, "unique_id": f"switch_{sw}", "object_id": sw,
            "command_topic": f"home/switch/{sw}/set", "optimistic": True, "device": act}))
    return msgs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", default="rw110")
    a = ap.parse_args()
    for _ in range(60):
        try:
            requests.get(HA + "/api/onboarding", timeout=5)
            break
        except requests.RequestException:
            time.sleep(3)
    h = onboard()
    ensure_mqtt(h)
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="iort-setup")
    c.connect("127.0.0.1", 1883)
    c.loop_start()
    msgs = discovery(a.home)
    for topic, payload in msgs:
        c.publish(topic, json.dumps(payload), qos=1, retain=True).wait_for_publish()
    c.loop_stop()
    c.disconnect()
    time.sleep(5)
    states = requests.get(HA + "/api/states", headers=h, timeout=30).json()
    doms = {}
    for s in states:
        d = s["entity_id"].split(".")[0]
        doms[d] = doms.get(d, 0) + 1
    print(json.dumps({"discovery_messages": len(msgs), "entities_by_domain": doms}, indent=1))


if __name__ == "__main__":
    main()
