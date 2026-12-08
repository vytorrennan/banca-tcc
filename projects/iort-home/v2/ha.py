"""Bring up N unmodified Home Assistant instances (official image, chroot) with one broker each."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests

IMG = "ghcr.io/home-assistant/home-assistant@sha256:fbbd521bd989893b6c350877d17e1eb1126b6a1bfb715c28e6945f1c82ae0093"
B = Path("/content/ha")
R = B / "rootfs"
HERE = Path(__file__).resolve().parent


def sh(c, **k):
    return subprocess.run(c, shell=True, check=True, **k)


def image():
    if (B / "ok").exists():
        return
    B.mkdir(exist_ok=True)
    if not Path("/content/had/manifest.json").exists():
        sh(f"skopeo copy -q docker://{IMG} dir:/content/had")
    if not (R / "usr/local/bin/python3").exists():
        R.mkdir(exist_ok=True)
        for l in json.load(open("/content/had/manifest.json"))["layers"]:
            f = "/content/had/" + l["digest"].split(":")[1]
            z = "--zstd" if "zstd" in l["mediaType"] else "-z"
            names = subprocess.run(["tar", z, "-tf", f], capture_output=True, text=True).stdout.split("\n")
            for n in names:
                b = os.path.basename(n)
                if b.startswith(".wh."):
                    d = R / os.path.dirname(n)
                    if b == ".wh..wh..opq":
                        shutil.rmtree(d, ignore_errors=True)
                    elif (d / b[4:]).is_dir() and not (d / b[4:]).is_symlink():
                        shutil.rmtree(d / b[4:])
                    else:
                        (d / b[4:]).unlink(missing_ok=True)
            sh(f"tar {z} -xf {f} -C {R} --exclude='.wh.*' --exclude='dev/*'")
    (B / "ok").write_text(IMG)


def mounts():
    for d in ("proc", "dev", "sys"):
        (R / d).mkdir(exist_ok=True)
        if not os.path.ismount(R / d):
            sh(f"mount --bind /{d} {R}/{d}")
    sh(f"cp -L /etc/resolv.conf {R}/etc/resolv.conf")


def write(cfg, port, sensors):
    sys.path.insert(0, str(HERE))
    import hub
    c = hub.configuration(port)
    c["automation"] = hub.automations(sensors)
    (cfg / "configuration.yaml").write_text(json.dumps(c, indent=1, ensure_ascii=False))


def start(i):
    http, mq = 8200 + i, 1900 + i
    (B / f"mq{i}.conf").write_text(f"listener {mq} 127.0.0.1\nallow_anonymous true\npersistence false\nmax_queued_messages 0\nmax_inflight_messages 0\nset_tcp_nodelay true\n")
    subprocess.Popen(["mosquitto", "-c", str(B / f"mq{i}.conf")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    subprocess.Popen(["chroot", str(R), "/bin/sh", "-c", f"PATH=/usr/local/bin:/usr/bin:/bin exec python3 -m homeassistant -c /config{i}"],
                     stdout=open(B / f"ha{i}.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    return http, mq


def wait(http):
    for _ in range(180):
        try:
            if requests.get(f"http://127.0.0.1:{http}/api/onboarding", timeout=3).status_code < 500:
                return
        except requests.RequestException:
            pass
        time.sleep(1)
    raise SystemExit("Home Assistant did not start")


def onboard(http, mq):
    u = f"http://127.0.0.1:{http}"
    cid = u + "/"
    code = requests.post(u + "/api/onboarding/users", json={"client_id": cid, "name": "t", "username": "t", "password": os.urandom(12).hex(), "language": "en"}, timeout=30).json()["auth_code"]
    tok = requests.post(u + "/auth/token", data={"grant_type": "authorization_code", "code": code, "client_id": cid}, timeout=30).json()["access_token"]
    h = {"Authorization": "Bearer " + tok}
    requests.post(u + "/api/onboarding/core_config", headers=h, json={}, timeout=30)
    requests.post(u + "/api/onboarding/analytics", headers=h, json={}, timeout=30)
    f = requests.post(u + "/api/config/config_entries/flow", headers=h, json={"handler": "mqtt"}, timeout=60).json()
    if f.get("type") == "menu":
        f = requests.post(u + f"/api/config/config_entries/flow/{f['flow_id']}", headers=h, json={"next_step_id": "broker"}, timeout=30).json()
    r = requests.post(u + f"/api/config/config_entries/flow/{f['flow_id']}", headers=h, json={
        "broker": "127.0.0.1", "port": mq, "protocol": "5", "other_settings": {"set_client_cert": False, "set_ca_cert": "off", "transport": "tcp"}}, timeout=60).json()
    if r.get("type") != "create_entry":
        raise SystemExit(f"MQTT flow: {r}")
    return h


def main():
    n = int(sys.argv[1])
    image()
    mounts()
    sh("pkill -f '[h]omeassistant -c' ; pkill mosquitto; sleep 3; true")
    raw = json.load(open(HERE / "sensors.json"))
    import paho.mqtt.client as mqtt

    import hub
    up = []
    for i in range(n):
        cfg = R / f"config{i}"
        shutil.rmtree(cfg, ignore_errors=True)
        cfg.mkdir()
        write(cfg, 8200 + i, raw)
        up.append(start(i))
        time.sleep(4)
    for i, (http, mq) in enumerate(up):
        wait(http)
        h = onboard(http, mq)
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        c.connect("127.0.0.1", mq)
        c.loop_start()
        for t, p in hub.discovery(raw):
            c.publish(t, json.dumps(p), qos=1, retain=True).wait_for_publish(10)
        time.sleep(6)
        for act in ("turn_off", "turn_on"):  # re-attach the triggers, now that MQTT exists (reload skips unchanged automations)
            requests.post(f"http://127.0.0.1:{http}/api/services/automation/{act}", headers=h, json={"entity_id": "all"}, timeout=60).raise_for_status()
        time.sleep(2)
        c.loop_stop()
        import websocket  # confirm the HTTP port, or Home Assistant reverts it and restarts after 5 minutes
        ws = websocket.create_connection(f"ws://127.0.0.1:{http}/api/websocket", timeout=30)
        ws.recv()
        ws.send(json.dumps({"type": "auth", "access_token": h["Authorization"][7:]}))
        ws.recv()
        ws.send(json.dumps({"id": 1, "type": "http/config/promote"}))
        print(ws.recv()[:200])
        ws.close()
        s = requests.get(f"http://127.0.0.1:{http}/api/states", headers=h, timeout=30).json()
        d = {}
        for x in s:
            k = x["entity_id"].split(".")[0]
            d[k] = d.get(k, 0) + 1
        print(i, http, mq, d, flush=True)


if __name__ == "__main__":
    main()
